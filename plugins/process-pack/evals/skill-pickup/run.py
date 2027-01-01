#!/usr/bin/env python3
"""
Counts whether skills load by themselves. Each request in requests.json says
what somebody wants and names no skill. Each runs with the pack as it was
(--before, a git ref) and as it is in this checkout.

A right load is a skill listed for that request. A wrong load is any other skill,
of the pack or not. Only Claude Code is run. It needs a sign-in, and each run
costs one or two short calls of the model.

  python3 run.py --before <ref> [--repeats 2] [--only bug,spec] [--model haiku] [--json out.json]
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACK = HERE.parents[1]
REPO = PACK.parents[1]
ACTIVE = ["lane-planner", "dispatch-brief", "lane-board", "verification-gates", "fleet-triage",
          "root-cause-first", "feedback-triage", "stub-first-planning"]
# What pp-upgrade wrote into AGENTS.md before the list of moments existed.
OLD_BLOCK = """<!-- process-pack:begin -->
This repository uses the process-pack harness (`.process/harness.json`).
Read `.process/principles.md` and `.process/goals.md` before making design decisions.
Run checks through `pp-check` so exact-SHA receipts and zero-work guards stay valid before push or PR creation.
<!-- process-pack:end -->
"""


def make_repo(folder, pack):
    """A level 0 repository that is up to date with this pack."""
    (folder / ".process").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(folder)], check=True)
    version = json.loads((pack / ".claude-plugin/plugin.json").read_text())["version"]
    (folder / ".process/harness.json").write_text(json.dumps({
        "version": "1.0", "pack_version": version, "repo_name": "shop", "level": 0, "enabled": True, "active_skills": ACTIVE}))
    sync = pack / "tools/pp-skills/pp_skills.py"
    if sync.exists():
        subprocess.run([sys.executable, str(sync), "sync"], cwd=folder, check=True, stdout=subprocess.DEVNULL)
    else:
        (folder / "AGENTS.md").write_text(OLD_BLOCK)
    (folder / "CLAUDE.md").write_text("@AGENTS.md\n")
    return folder


def ask(repo, pack, request, model):
    """The pack's skills that were loaded, in order, and what went wrong if anything did."""
    command = ["claude", "-p", request["ask"], "--plugin-dir", str(pack), "--setting-sources", "project", "--tools", "Skill",
               "--allowedTools", "Skill", "--strict-mcp-config", "--no-session-persistence", "--max-turns", "2",
               "--model", model, "--output-format", "stream-json", "--verbose"]
    env = {**os.environ, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
    try:
        out = subprocess.run(command, cwd=repo, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120).stdout
    except subprocess.TimeoutExpired:
        return {"loaded": [], "error": "took over 120 s"}
    loaded, listed, error, context = [], [], "no result", False
    for line in out.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("subtype") == "init":
            listed = event.get("skills", [])
        if event.get("type") == "assistant":
            loaded += [part["input"].get("skill", "") for part in event["message"]["content"]
                       if part.get("type") == "tool_use" and part["name"] == "Skill"]
        if event.get("type") == "result":
            error = None if event.get("subtype") in ("success", "error_max_turns") and not (
                event.get("is_error") and event.get("subtype") == "success") else str(event.get("result") or event.get("subtype"))[:200]
    return {"loaded": [name.split(":")[-1] for name in loaded], "listed": listed, "error": error}


def main():
    options = argparse.ArgumentParser()
    options.add_argument("--before", required=True)
    options.add_argument("--repeats", type=int, default=2)
    options.add_argument("--only", default="")
    options.add_argument("--model", default="haiku")
    options.add_argument("--at-once", type=int, default=4)
    options.add_argument("--json")
    options = options.parse_args()
    requests = [r for r in json.loads((HERE / "requests.json").read_text()) if not options.only or r["id"] in options.only.split(",")]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "old").mkdir()
        archive = subprocess.run(["git", "-C", str(REPO), "archive", options.before], check=True, capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", str(tmp / "old")], input=archive, check=True)
        packs = {"before": tmp / "old" / PACK.relative_to(REPO), "after": PACK}
        repos = {arm: make_repo(tmp / arm / "shop", pack) for arm, pack in packs.items()}
        jobs = [(arm, r) for _ in range(options.repeats) for r in requests for arm in packs]
        with ThreadPoolExecutor(options.at_once) as pool:
            results = list(pool.map(lambda job: ask(repos[job[0]], packs[job[0]], job[1], options.model), jobs))
    rows = [{"arm": arm, "id": r["id"], "right": r["right"], **result} for (arm, r), result in zip(jobs, results)]
    if options.json:
        Path(options.json).write_text(json.dumps(rows, indent=1))
    print("| Request | Skill | Before | After |\n|---|---|---|---|")
    for r in requests:
        cells = [", ".join("+".join(x["loaded"]) or ("error" if x["error"] else "none") for x in rows if (x["arm"], x["id"]) == (arm, r["id"])) for arm in packs]
        print(f"| {r['id']} | {' or '.join(r['right']) or 'none'} | {cells[0]} | {cells[1]} |")
    for arm in packs:
        mine = [x for x in rows if x["arm"] == arm]
        wanted = [x for x in mine if x["right"]]
        right = sum(bool(set(x["loaded"]) & set(x["right"])) for x in wanted)
        wrong = sum(bool(set(x["loaded"]) - set(x["right"])) for x in mine)
        print(f"{arm}: right {right} of {len(wanted)}, wrong {wrong} of {len(mine)}, errors {sum(bool(x['error']) for x in mine)}")


if __name__ == "__main__":
    main()
