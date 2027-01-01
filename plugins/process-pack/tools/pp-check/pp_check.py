#!/usr/bin/env python3
"""
pp_check: language-agnostic diff-routed check runner, zero-work guard,
review-receipt stamper, and fail-closed O(log N) batch bisector.

Reads .process/harness.json from the current git repository and writes
exact-SHA receipts under <git-dir>/process-pack/, one set per worktree.

Standard library only.

Usage:
  python3 pp_check.py [--lane auto|fast_portable|full_native] [--base <ref>]
  python3 pp_check.py status [--base <ref>]
  python3 pp_check.py audit [--json]
  python3 pp_check.py record-review --reviewer <name> --verdict pass|fail [--rounds N]
  python3 pp_check.py bisect --good <ref> [--bad HEAD] [--lane auto|fast_portable|full_native]
  python3 pp_check.py --dry-run
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN_ROOT = HERE.parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "harness-common"))
sys.path.insert(0, str(PLUGIN_ROOT / "tools" / "pp-skills"))

import harness_common as hc  # noqa: E402
import pp_skills  # noqa: E402


def run_check(cwd, lane_arg="auto", explicit_base=None, write_receipt_flag=True, quiet=False):
    root = hc.repo_root(cwd)
    if root is None:
        print("[pp-check] ERROR: not inside a git repository.", file=sys.stderr)
        return 2
    harness = hc.load_harness(root)
    if harness is None:
        print("[pp-check] ERROR: .process/harness.json not found or disabled.", file=sys.stderr)
        return 2

    base_ref = hc.resolve_base_ref(root, harness, explicit_base=explicit_base)
    changed = hc.diff_files_against_base(root, base_ref)
    checks = harness.get("checks") or {}

    if lane_arg == "auto":
        lane_name, lane_cfg = hc.route_check_lane(harness, changed)
    else:
        lane_name = lane_arg
        lane_cfg = checks.get(lane_arg)

    if not lane_name or not isinstance(lane_cfg, dict) or not lane_cfg.get("command"):
        print(f"[pp-check] ERROR: no check command configured for lane `{lane_arg}`.", file=sys.stderr)
        return 2

    cmd = lane_cfg["command"]
    zero_cfg = lane_cfg.get("zero_work") or {}
    zw_enabled = zero_cfg.get("enabled", True)
    min_tests = int(zero_cfg.get("min_tests", 1))
    budget = lane_cfg.get("budget_seconds")

    if not quiet:
        print(f"[pp-check] lane={lane_name} base={base_ref or 'HEAD'} changed={len(changed)} cmd=`{cmd}`")

    start = time.monotonic()
    proc = subprocess.run(
        cmd,
        shell=True,
        cwd=str(root),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    duration_s = round(time.monotonic() - start, 2)
    output = proc.stdout or ""
    if not quiet and output:
        sys.stdout.write(output)
        if not output.endswith("\n"):
            sys.stdout.write("\n")

    tests_run = hc.parse_tests_run(output, zero_cfg, root=root)
    cmd_ok = proc.returncode == 0
    zw_ok = (not zw_enabled) or (tests_run >= min_tests)
    passed = cmd_ok and zw_ok

    sha = hc.current_head_sha(root)
    receipt = {
        "sha": sha,
        "lane": lane_name,
        "command": cmd,
        "exit_code": proc.returncode,
        "tests_run": tests_run,
        "min_tests": min_tests if zw_enabled else 0,
        "zero_work_passed": zw_ok,
        "duration_s": duration_s,
        "budget_seconds": budget,
        "passed": passed,
    }
    if write_receipt_flag and sha:
        hc.write_receipt(root, "check", receipt)

    if not quiet:
        if not cmd_ok:
            print(f"[pp-check] FAIL: command exited {proc.returncode} in {duration_s}s.", file=sys.stderr)
        elif not zw_ok:
            print(
                f"[pp-check] FAIL (zero-work guard): command exited 0 but executed {tests_run} test(s) "
                f"(required >= {min_tests}). Configure checks.{lane_name}.zero_work.regex or junit_path if your runner uses custom output.",
                file=sys.stderr,
            )
        else:
            budget_note = f" (OVER budget {budget}s)" if budget and duration_s > budget else ""
            print(f"[pp-check] PASS: lane={lane_name} sha={str(sha)[:8]} tests_run={tests_run} duration={duration_s}s{budget_note}")

    return 0 if passed else 1


def cmd_record_review(cwd, reviewer, verdict, rounds, notes=None):
    root = hc.repo_root(cwd)
    if root is None:
        print("[pp-check] ERROR: not inside a git repository.", file=sys.stderr)
        return 2
    sha = hc.current_head_sha(root)
    if not sha:
        print("[pp-check] ERROR: no HEAD commit to stamp.", file=sys.stderr)
        return 2
    payload = {
        "sha": sha,
        "reviewer": reviewer,
        "verdict": verdict,
        "rounds": rounds,
    }
    if notes:
        payload["notes"] = notes
    path = hc.write_receipt(root, "review", payload)
    print(f"[pp-check] recorded review receipt ({verdict}) for {sha[:8]} by {reviewer} -> {path}")
    return 0


def _detect_repo_signals(root):
    stacks = []
    markers = [
        ("Cargo.toml", "rust"),
        ("package.json", "node/ts"),
        ("pyproject.toml", "python"),
        ("go.mod", "go"),
        ("Package.swift", "swift"),
        ("blood.toml", "blood"),
    ]
    for fname, label in markers:
        if (root / fname).exists():
            stacks.append(label)
    if not stacks and any(root.glob("**/blood.toml")):
        stacks.append("blood")

    workflows_dir = root / ".github" / "workflows"
    workflows = sorted(p.name for p in workflows_dir.glob("*.y*ml")) if workflows_dir.is_dir() else []

    log_out = hc.run_git(root, "log", "-n", "50", "--oneline") or ""
    reverts = sum(1 for line in log_out.splitlines() if "revert" in line.lower() or "hotfix" in line.lower())

    has_pointer = False
    for doc_name in ("AGENTS.md", "CLAUDE.md"):
        doc = root / doc_name
        if doc.exists():
            try:
                if "<!-- process-pack:begin -->" in doc.read_text():
                    has_pointer = True
                    break
            except OSError:
                pass

    has_githooks = (root / ".githooks" / "pre-commit").exists() or (root / ".githooks" / "pre-push").exists()
    has_formal_files = any(
        bool(list(root.glob(pat)))
        for pat in ("**/*.tla", "**/*.als", "**/*.lean")
    )
    return {
        "stacks": stacks,
        "ci_workflows": workflows,
        "recent_reverts_or_hotfixes_in_50": reverts,
        "has_agents_pointer": has_pointer,
        "has_githooks": has_githooks,
        "has_formal_files": has_formal_files,
    }


def _rung_status(items):
    present = sum(1 for _, ok in items if ok)
    if present == len(items):
        return "present"
    if present == 0:
        return "missing"
    return "partial"


def build_audit_report(cwd):
    root = hc.repo_root(cwd)
    if root is None:
        return None

    harness_path = root / hc.HARNESS_RELATIVE_PATH
    harness = None
    harness_disabled = False
    if harness_path.exists():
        try:
            raw = json.loads(harness_path.read_text())
            if isinstance(raw, dict):
                harness = raw
                harness_disabled = raw.get("enabled") is False
        except (OSError, ValueError):
            harness = None

    h = harness or {}
    signals = _detect_repo_signals(root)
    installed_ver = hc.installed_pack_version()
    repo_ver = h.get("pack_version")
    drift = bool(installed_ver and repo_ver and hc.is_version_behind(repo_ver, installed_ver))

    checks_cfg = h.get("checks") or {}
    has_any_check = any(isinstance(checks_cfg.get(k), dict) and checks_cfg[k].get("command") for k in ("fast_portable", "full_native"))
    has_both_lanes = all(isinstance(checks_cfg.get(k), dict) and checks_cfg[k].get("command") for k in ("fast_portable", "full_native"))
    has_zero_work = any(
        isinstance(checks_cfg.get(k), dict) and (checks_cfg[k].get("zero_work") or {}).get("enabled", True) and checks_cfg[k].get("command")
        for k in ("fast_portable", "full_native")
    )
    has_budget = any(
        isinstance(checks_cfg.get(k), dict) and bool(checks_cfg[k].get("budget_seconds"))
        for k in ("fast_portable", "full_native")
    )

    review_cfg = h.get("review_policy") or {}
    fleet_cfg = h.get("fleet_triage") or {}
    principles_rel = h.get("principles_file", ".process/principles.md")
    goals_rel = h.get("goals_file", ".process/goals.md")

    rungs = {
        "L0": [
            (".process/repo.yaml exists", (root / ".process" / "repo.yaml").exists()),
            ("active skills copied and listed (pp_skills.py sync)", bool(h.get("active_skills")) and not harness_disabled and not pp_skills.check(root)),
        ],
        "L1": [
            (".process/harness.json exists", harness is not None),
            (f"{principles_rel} exists", (root / principles_rel).exists()),
            (f"{goals_rel} exists", (root / goals_rel).exists()),
            ("check command + zero-work guard configured", has_any_check and has_zero_work),
            ("review_policy sets independent reviewer + round cap", bool(review_cfg.get("independent_reviewer")) and bool(review_cfg.get("max_rounds"))),
            ("managed process-pack pointer in AGENTS.md", signals["has_agents_pointer"]),
        ],
        "L2": [
            ("diff-routed fast_portable + full_native lanes", has_both_lanes),
            ("repeat check budget_seconds declared", has_budget),
            ("review_policy.triggers declared for risk paths", bool(review_cfg.get("triggers"))),
            ("fleet_triage thresholds or prune_command configured", bool(fleet_cfg.get("max_open_prs") or fleet_cfg.get("prune_command"))),
        ],
        "L3": [
            ("ABBA benchmarks declared in harness.json", bool(h.get("benchmarks"))),
        ],
        "L4": [
            ("path-to-model invariants declared in harness.json", bool(h.get("invariants"))),
        ],
    }

    summary = {}
    for rung, items in rungs.items():
        summary[rung] = {
            "status": _rung_status(items),
            "missing": [label for label, ok in items if not ok],
            "present": [label for label, ok in items if ok],
        }

    # Recommend one single-rung next step
    if drift:
        recommended = f"Sync pack_version ({repo_ver} -> {installed_ver}) and review new hooks"
    else:
        recommended = "Maintain current harness (L4 complete)"
        for rung in ("L0", "L1", "L2", "L3", "L4"):
            if summary[rung]["status"] != "present":
                recommended = f"Upgrade to {rung}: {', '.join(summary[rung]['missing'][:3])}"
                break

    return {
        "repo": h.get("repo_name") or root.name,
        "root": str(root),
        "declared_level": h.get("level") if harness is not None else None,
        "target_level": h.get("target_level") if harness is not None else None,
        "disabled": harness_disabled,
        "pack_version": repo_ver,
        "installed_pack_version": installed_ver,
        "version_drift": drift,
        "signals": signals,
        "rungs": summary,
        "recommended_next_step": recommended,
    }


def format_audit_markdown(report):
    lvl = f"L{report['declared_level']}" if report["declared_level"] is not None else "unconfigured"
    if report.get("disabled"):
        lvl += " (disabled)"
    ver_note = report["pack_version"] or "none"
    if report["version_drift"]:
        ver_note += f" (behind installed {report['installed_pack_version']})"
    stacks = ", ".join(report["signals"]["stacks"]) or "unknown"
    workflows = ", ".join(report["signals"]["ci_workflows"]) or "none"

    lines = [
        f"# Process-Pack Readiness Audit: `{report['repo']}`",
        "",
        f"- **Current level:** {lvl} | **pack_version:** {ver_note}",
        f"- **Detected stack(s):** {stacks} | **CI workflows:** {workflows}",
        f"- **Recent reverts/hotfixes (last 50 commits):** {report['signals']['recent_reverts_or_hotfixes_in_50']}",
        f"- **Cross-runtime coverage:** AGENTS.md pointer={'yes' if report['signals']['has_agents_pointer'] else 'no'}, .githooks={'yes' if report['signals']['has_githooks'] else 'no'}",
        "",
        "| Rung | Status | Missing items |",
        "|---|---|---|",
    ]
    for rung in ("L0", "L1", "L2", "L3", "L4"):
        r = report["rungs"][rung]
        missing = "; ".join(r["missing"]) if r["missing"] else "-"
        lines.append(f"| {rung} | {r['status']} | {missing} |")
    lines.append("")
    lines.append(f"**Recommended next step:** {report['recommended_next_step']}")
    return "\n".join(lines)


def cmd_audit(cwd, as_json=False):
    report = build_audit_report(cwd)
    if report is None:
        print("[pp-check] ERROR: not inside a git repository.", file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        print(format_audit_markdown(report))
    return 0


def cmd_status(cwd, explicit_base=None):
    root = hc.repo_root(cwd)
    harness = hc.load_harness(root) if root else None
    if harness is None:
        print("[pp-check] No active .process/harness.json in this repository.")
        return 1
    sha = hc.current_head_sha(root)
    base_ref = hc.resolve_base_ref(root, harness, explicit_base=explicit_base)
    changed = hc.diff_files_against_base(root, base_ref)
    lane, _ = hc.route_check_lane(harness, changed)
    info = {
        "repo": harness.get("repo_name") or root.name,
        "level": harness.get("level", 0),
        "pack_version": harness.get("pack_version"),
        "installed_pack_version": hc.installed_pack_version(),
        "head_sha": sha,
        "base_ref": base_ref,
        "changed_files": len(changed),
        "routed_lane": lane,
        "receipts": {
            "check": hc.read_receipt(root, "check"),
            "review": hc.read_receipt(root, "review"),
            "bench": hc.read_receipt(root, "bench"),
        },
    }
    print(json.dumps(info, indent=2))
    return 0


def cmd_bisect(cwd, good_ref, bad_ref="HEAD", lane="auto"):
    """Run fail-closed O(log N) git bisect using pp_check as the predicate."""
    root = hc.repo_root(cwd)
    if root is None:
        print("[pp-check] ERROR: not inside a git repository.", file=sys.stderr)
        return 2
    dirty = hc.run_git(root, "status", "--porcelain")
    if dirty:
        print("[pp-check] ERROR: working tree must be clean before bisect.", file=sys.stderr)
        return 2

    script = Path(__file__).resolve()
    pred_cmd = f"\"{sys.executable}\" \"{script}\" --lane {lane} --no-receipt --quiet"

    try:
        subprocess.run(["git", "bisect", "start", bad_ref, good_ref], cwd=root, check=True)
        res = subprocess.run(
            ["git", "bisect", "run", "sh", "-c", pred_cmd],
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        print(res.stdout)
        culprit = None
        for line in res.stdout.splitlines():
            # Newer git quotes the term: "is the first 'bad' commit"
            if "is the first bad commit" in line.replace("'", ""):
                culprit = line.split()[0]
                break
        if culprit:
            print(f"[pp-check] bisect isolated first bad commit: {culprit}")
            return 0
        return res.returncode or 1
    finally:
        subprocess.run(["git", "bisect", "reset"], cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _dry_run():
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="pp-check-"))
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
    (root / ".process").mkdir()
    (root / "pkg").mkdir()

    # Check script reads pkg/val.txt: fails if "BROKEN", prints 0 tests if "ZERO", else passes 3 tests
    runner = root / "run_tests.py"
    runner.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "val = Path('pkg/val.txt').read_text().strip()\n"
        "if val == 'BROKEN':\n"
        "    print('test result: FAILED. 2 passed; 1 failed; 0 ignored')\n"
        "    sys.exit(1)\n"
        "if val == 'ZERO':\n"
        "    print('test result: ok. 0 passed; 0 failed; 0 ignored')\n"
        "    sys.exit(0)\n"
        "print('test result: ok. 3 passed; 0 failed; 0 ignored')\n"
    )
    (root / ".process" / "harness.json").write_text(json.dumps({
        "version": "1.0",
        "pack_version": "1.8.0",
        "level": 2,
        "default_base": "main",
        "checks": {
            "fast_portable": {
                "command": f"\"{sys.executable}\" run_tests.py",
                "watch_globs": ["pkg/**"],
                "zero_work": {"enabled": True, "min_tests": 1},
            }
        },
    }))
    (root / "pkg" / "val.txt").write_text("OK\n")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "good base"], cwd=root, check=True)
    good_sha = hc.current_head_sha(root)

    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}")

    # 1. Passing run stamps exact-SHA receipt with tests_run=3
    rc1 = run_check(str(root), lane_arg="auto", quiet=True)
    rec1 = hc.read_receipt(root, "check")
    check("passing check stamps receipt", rc1 == 0 and rec1 and rec1["sha"] == good_sha and rec1["tests_run"] == 3)

    # 2. Zero-work run fails closed even though command exited 0
    (root / "pkg" / "val.txt").write_text("ZERO\n")
    rc2 = run_check(str(root), lane_arg="auto", quiet=True)
    rec2 = hc.read_receipt(root, "check")
    check("zero-work run fails closed", rc2 == 1 and rec2 and rec2["passed"] is False and rec2["zero_work_passed"] is False)

    # 3. Record review stamps review receipt
    (root / "pkg" / "val.txt").write_text("OK\n")
    rc3 = cmd_record_review(str(root), "independent-model", "pass", 1)
    rrec = hc.read_receipt(root, "review")
    check("record-review writes receipt", rc3 == 0 and rrec and rrec["verdict"] == "pass" and rrec["reviewer"] == "independent-model")

    # 4. Bisect isolates planted bad commit in a 4-commit batch
    subprocess.run(["git", "checkout", "-q", "-b", "batch"], cwd=root, check=True)
    for i, val in enumerate(["OK", "OK", "BROKEN", "BROKEN"], start=1):
        (root / "pkg" / "val.txt").write_text(f"{val}\n")
        (root / "pkg" / f"step{i}.txt").write_text(f"{i}\n")
        subprocess.run(["git", "add", "-A"], cwd=root, check=True)
        subprocess.run(["git", "commit", "-q", "-m", f"step {i} ({val})"], cwd=root, check=True)
        if i == 3:
            planted_bad_sha = hc.current_head_sha(root)

    # Run bisect and verify it isolates commit 3
    script = Path(__file__).resolve()
    res = subprocess.run(
        [sys.executable, str(script), "bisect", "--good", good_sha, "--bad", "HEAD", "--lane", "fast_portable"],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    check("bisect isolates planted bad commit", res.returncode == 0 and planted_bad_sha in res.stdout)

    # 5. Audit report works on configured repo and unconfigured repo
    rep = build_audit_report(str(root))
    md = format_audit_markdown(rep)
    check("audit reports L0-L4 scorecard on configured repo", rep is not None and "L1" in rep["rungs"] and "| L2 |" in md)

    empty_repo = Path(tempfile.mkdtemp(prefix="pp-audit-empty-"))
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=empty_repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=empty_repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=empty_repo, check=True)
    (empty_repo / "Cargo.toml").write_text("[package]\nname='x'\n")
    subprocess.run(["git", "add", "-A"], cwd=empty_repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=empty_repo, check=True)
    rep_empty = build_audit_report(str(empty_repo))
    check("audit detects stack and recommends L0 on fresh repo", rep_empty is not None and "rust" in rep_empty["signals"]["stacks"] and rep_empty["recommended_next_step"].startswith("Upgrade to L0"))

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


def main():
    if "--dry-run" in sys.argv:
        _dry_run()

    # Subcommands: status, record-review, bisect; default: run
    args = sys.argv[1:]
    if args and args[0] == "status":
        p = argparse.ArgumentParser(prog="pp_check.py status")
        p.add_argument("--base", default=None)
        ns = p.parse_args(args[1:])
        sys.exit(cmd_status(os.getcwd(), explicit_base=ns.base))

    if args and args[0] == "audit":
        p = argparse.ArgumentParser(prog="pp_check.py audit")
        p.add_argument("--json", action="store_true")
        ns = p.parse_args(args[1:])
        sys.exit(cmd_audit(os.getcwd(), as_json=ns.json))

    if args and args[0] == "record-review":
        p = argparse.ArgumentParser(prog="pp_check.py record-review")
        p.add_argument("--reviewer", required=True)
        p.add_argument("--verdict", choices=["pass", "fail"], required=True)
        p.add_argument("--rounds", type=int, default=1)
        p.add_argument("--notes", default=None)
        ns = p.parse_args(args[1:])
        sys.exit(cmd_record_review(os.getcwd(), ns.reviewer, ns.verdict, ns.rounds, ns.notes))

    if args and args[0] == "bisect":
        p = argparse.ArgumentParser(prog="pp_check.py bisect")
        p.add_argument("--good", required=True)
        p.add_argument("--bad", default="HEAD")
        p.add_argument("--lane", default="auto", choices=["auto", "fast_portable", "full_native"])
        ns = p.parse_args(args[1:])
        sys.exit(cmd_bisect(os.getcwd(), ns.good, ns.bad, ns.lane))

    p = argparse.ArgumentParser(prog="pp_check.py")
    p.add_argument("--lane", default="auto", choices=["auto", "fast_portable", "full_native"])
    p.add_argument("--base", default=None)
    p.add_argument("--no-receipt", action="store_true")
    p.add_argument("--quiet", action="store_true")
    ns = p.parse_args(args)
    sys.exit(run_check(os.getcwd(), lane_arg=ns.lane, explicit_base=ns.base, write_receipt_flag=not ns.no_receipt, quiet=ns.quiet))


if __name__ == "__main__":
    main()
