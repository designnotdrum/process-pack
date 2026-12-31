---
name: fleet-triage
description: Use when a multi-agent run stalls, open PRs pile past ~10, merges stop for over an hour, model quota spikes unexpectedly, or disk space drops across build machines. Takes one read-only snapshot across all environments, cuts quota/chatter loops, clears superseded PRs, and restores deterministic throughput.
---

# Fleet Triage: Unblocking Multi-Agent Logjams

## When this triggers

Pause new dispatches and run this protocol whenever any of these happen:

- Open PRs against a repo climb past ~10 (especially drafts or overlapping branches).
- Merges stop moving for more than an hour while agents remain busy.
- Model quota jumps by more than 10% in an hour without matching merged output.
- A build machine drops low on disk space or stalls under lock contention.

Do not send another round of steering messages to busy agents before taking the snapshot below. Steering an already-bloated relay loop only compounds the token burn.

## Step 1: Take one read-only snapshot across all environments

Collect four concrete facts before changing anything:

1. **Threads and quotas.** List running and waiting threads across every connected machine, with item counts, session log sizes, and live quota usage. Watch for bloated orchestrator threads (>300 items or multi-megabyte transcripts) and retired parent threads still waking up on orphaned delegates.
2. **PR queue and serial locks.** List every open PR grouped by Ready vs Draft, base branch, and file count, plus what currently holds any single-slot build or merge lock. Separate dead/superseded drafts from real remaining work.
3. **Disk usage.** Check `df -h`, the top build/worktree directories, and OS-level reclaimable space (such as `/private/tmp` scratch folders and macOS APFS local snapshots) on each machine.
4. **Milestone reality.** Split remaining blockers strictly into **Phase 1** (what must land for today's shippable goal) and **Phase 2** (everything else).

## Step 2: Apply the five immediate fixes in order

1. **Stop the quota bleed and kill relay loops.**
   - Cancel or re-home attached delegates *before* settling a retired parent thread so an idle parent never keeps waking on child completions.
   - Cap orchestrator threads at ~250-300 items (or one milestone), then hand off to a fresh thread with a short state file.
   - Ban cross-thread acknowledgement pings ("confirming receipt", "checking if worker X got it"). Agents read shared state (board/ledger, git refs, check receipts), act once, and stop.
   - Enforce a live quota circuit breaker: above 70% weekly usage on a paid tier, stop parallel paid fan-out and route mechanical/test work to cheaper or local models.

2. **Jump the gate unblocker to the front and shrink the PR list.**
   - If a CI or landing-gate PR unblocks the rest of the queue (for example, splitting fast portable checks from scarce hardware-locked checks), move it ahead of housekeeping or broken branches.
   - Verify superseded drafts line-by-line against `main` and active stacks, then close every 100%-covered draft immediately with a link to what supersedes it.
   - Stop opening 1-to-3-file micro-PRs directly against `main`; batch portable work on an integration branch and land coarse milestone PRs.

3. **Dry-run the landing gate on one real diff.**
   - Whenever check routing or merge scripts change, run a dry-run on one real portable PR before starting a wave. Confirm portable diffs do not accidentally fall through into a full or hardware-locked check.

4. **Reclaim disk deterministically, never via forensic LLM audits.**
   - Reproducible build outputs (`target/`, old check logs, temporary scratch directories) and clean git worktrees whose commits are preserved in `.git` are disposable. Prune them with a short deterministic script/cron, preserving dirty checkouts, active locks, and explicitly locked directories.
   - On macOS build hosts, include stale `/private/tmp` scratch folders and thin local APFS snapshots when disk space does not move after deleting files.
   - Never spend an agent's context running multi-hour provenance audits to reclaim reproducible build artifacts.

5. **Freeze side quests until Phase 1 ships.**
   - Keep housekeeping, polish, and Phase 2 branches off scarce serial locks until Phase 1 reaches its verifiable ship/trial gate.
   - Track progress in one short scoreboard with four numbers: Phase 1 blockers left, Phase 2 blockers left, open PR count, and live quota.

## Red flags

- Two orchestrator threads (retired and active) waking on the same worker's completions.
- Paid frontier models doing serial mechanical fixes while cheap/local workers sit idle.
- A cleanup or polish PR hogging the single merge lock ahead of a gate fix.
- Reproducible build artifacts accumulating because an agent is auditing git provenance instead of deleting `target/`.
- Dozens of draft PRs left open after their changes were consolidated elsewhere.
