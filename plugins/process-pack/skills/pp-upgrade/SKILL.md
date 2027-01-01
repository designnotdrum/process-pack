---
name: pp-upgrade
description: Use when onboarding an existing repo to the process-pack harness, advancing a repo up the L0-L4 maturity ladder, or upgrading a repo after a new process-pack version ships (especially when repo-bootstrap reports an upgrade available). Audits current readiness, proposes one single-rung upgrade PR, wires hooks and cross-runtime pointers, and proves each new gate fails closed before shipping.
---

# pp-upgrade: Incremental Repo Harness Adoption & Upgrade

## Default stance

Upgrade a repository one maturity rung at a time, in a dedicated pull request, and prove every new gate fails closed before declaring the upgrade done. Never try to jump an unconfigured repo from L0 to L4 in one change, and never wire a gate without testing that it actually blocks a bad input.

## Applicability gate

Use this skill whenever any of the following holds:

- A repo has no `.process/harness.json` yet and should adopt automated process-pack hooks, checks, and judgment files.
- The `repo-bootstrap` session hook reports that `.process/harness.json`'s `pack_version` trails the installed `process-pack` version.
- A repo owner asks to move a repo up one rung on the L0-L4 maturity ladder or add a specific gate (zero-work guard, diff-routed checks, independent review cap, interleaved ABBA benchmark, or path-to-model invariants).

## The L0-L4 maturity ladder

Different repositories warrant different harness weight. Pick the lowest rung that covers the repo's real failure modes:

- **L0 (Onboarded):** `.process/repo.yaml` exists (via `pp-init`) with gotchas, protected paths, stub patterns, and never-wait checks. `active_skills` in `.process/harness.json` names the skills this repo wants, and `tools/pp-skills/pp_skills.py check` passes, so every harness lists them on a fresh clone.
- **L1 (Judgment + Fail-Closed Basics):**
  - `.process/harness.json` exists with `level: 1`, validated against `constants/schemas/harness.schema.json`.
  - `.process/principles.md` (durable tradeoffs, defaults, hard invariants, <= 60 lines) and `.process/goals.md` (subsystem priorities, check budgets, verification bars, <= 60 lines) exist and are read fresh by `repo-bootstrap`.
  - Test command is wrapped via `tools/pp-check/pp_check.py` with the **zero-work guard** enabled (`tests_run >= min_tests`, exact-SHA check receipt).
  - `brief_check: true` refuses a delegate whose brief lacks a required block. Offer it to a repo that hands out work, at any level. Run `pp_skills.py sync` after setting it, and tell the owner which harnesses ask to trust the new hook.
  - `gate_on` is chosen with the owner. `every_push`, the default, asks for the receipt at each push and pull request. `ready` lets drafts and pushes to them through and asks when a pull request is marked ready or created ready, which fits a repo that pushes failing tests first.
  - `review_policy` sets an independent reviewer, `require_live_repro: true`, and `max_rounds: 2`.
  - Mechanical rules previously living as prose in agent instruction files are moved into `protected_paths`, lints, or hooks.
- **L2 (Fast Loop + Multi-Agent Throughput):**
  - Diff-routed check lanes (`checks.fast_portable` vs `checks.full_native`) with explicit `watch_globs` and repeat `budget_seconds`.
  - Coarse milestone batching with fail-closed `O(log N)` bisect (`pp_check.py bisect`) on integration branches.
  - `review_policy.triggers` configured for high-risk globs (auth, deploy, migrations).
  - `fleet_triage` thresholds (`max_open_prs`, `weekly_quota_breaker_pct`, deterministic `prune_command`) configured.
- **L3 (Empirical + Performance Shift-Left):**
  - One to three critical hot paths declared under `benchmarks` and gated with `tools/abba-bench/abba_bench.py` (interleaved `A-B-B-A` against base ref, exact-SHA bench receipt).
  - High-risk modules carry a mutation or fault-injection check so weak tests fail pre-merge.
  - Coordinators empirically verify sub-agent proposals against primary sources or a falsifying check before escalating.
- **L4 (Formal Proofs + Deterministic Simulation):**
  - Critical state machines, queues, retries, sync, or billing paths are mapped under `invariants` (`watch_globs` -> `model_globs`), enforced by `commit-gate`.
  - Concurrency and failure paths run under seeded deterministic simulation.

## Step 1: Read-only readiness audit

Before editing any file, run `tools/pp-check/pp_check.py audit` to generate a deterministic 1-screen Readiness Scorecard (works even on an unconfigured repo). Then add any repo-specific context from mining:

1. Review the scorecard's L0 through L4 table (`present`, `partial`, `missing`), detected stacks, CI workflows, and recent revert/hotfix count.
2. Measure or inspect the current repeat check command and wall-clock time.
3. Highlight which failure class actually hurts this repo (broken tests passing on 0 runs, slow check loops, silent perf regressions, unreviewed risk paths, state races).
4. Present the scorecard and recommend **one** next rung (or a version-bump sync if only `pack_version` drifted).

Wait for human confirmation of the target rung unless the user already named it explicitly.

## Step 2: Apply the single-rung upgrade

Execute only what belongs to the chosen rung:

1. **Write or update `.process/harness.json`** validated against `constants/schemas/harness.schema.json`. Set `pack_version` to the installed `process-pack` version and `level` to the newly achieved rung.
2. **Draft `.process/principles.md` and `.process/goals.md`** (L1+) by mining existing architecture docs, ADRs, and READMEs first. Keep each file under 60 lines so `repo-bootstrap` can inline them fresh without bloating context. Present both drafts for the owner to sharpen.
3. **Wire cross-runtime pickup** (from L0 on) so every agent harness works under the same rules:
   - Run `tools/pp-skills/pp_skills.py sync` after each change of `active_skills` or `pack_version`, and commit what it writes. It copies the active skills to `.agents/skills`. Those copies are the pack's: change a skill in the pack, not there. When it stops, it names the files in the way. Ask the owner which one stays.
   - For the harness that loads the pack as a plugin, declare the plugin in the repo's own settings (project scope), so a clone offers it. Never copy the skills into that harness's own skill folder too: it would list each one twice.
   - The same command writes the block between `<!-- process-pack:begin -->` and `<!-- process-pack:end -->` in `AGENTS.md`: when to use each active skill, and the pointers that fit this repo's level. Don't edit the block by hand. The moments come from `skills/when-to-use.json` in the pack, and the session-start message is made from the same file.
   - Check that each harness the team uses reads `AGENTS.md`. One that looks for another file name needs that set in its project settings.
   - Offer to install optional repo-local git hooks (`.githooks/pre-commit` calling `commit_gate.py --git-hook`, `.githooks/pre-push` calling `pr_and_push_gate.py --git-hook`) when non-plugin agent runtimes or terminal commits need identical mechanical enforcement.
4. **Add L2/L3/L4 mechanics** as applicable: diff-routed globs, `abba-bench` entries, or `invariants` mappings.

## Step 3: Prove every new gate fails closed

Before opening the upgrade PR or bumping `level`, run one live check for every gate added in this rung:

- Run `pp_check.py --lane auto` on the branch and confirm `tests_run > 0` and a valid exact-SHA check receipt is written.
- Confirm the zero-work parser actually reads the repo's test output (and set `zero_work.regex` or `zero_work.junit_path` if the runner uses a custom format).
- For `brief_check`, start one delegate with a one-line brief and confirm the refusal, then one with a complete brief.
- For `gate_on: "ready"`, confirm that a push to a draft passes and that marking it ready without a receipt is blocked.
- For any new `protected_paths` or `invariants` rule, dry-run or test one blocked case to confirm the glob matches as intended.
- For any new `benchmarks` entry (L3), run `abba_bench.py --all` once and record the baseline median wall-clock time.
- For L2 diff-routing changes, dry-run one portable diff and one native diff to confirm portable paths do not accidentally fall through to `full_native`.

## Named exceptions

- A version-only upgrade where `pack_version` advances with no schema or rung changes only needs the config bump and a clean `pp_check.py status` confirmation.
- Repositories with no test runner yet (pure documentation or static config repos) may stay at L0 or set `zero_work.enabled: false` explicitly in `.process/harness.json`, stating why.

## Escape hatch

A repo owner may set `"enabled": false` in `.process/harness.json` to pause all harness hooks cleanly without deleting the configuration, or set `PROCESS_PACK_SKIP_GATE="<reason>"` for a single emergency push.
