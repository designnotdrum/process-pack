---
name: slice-workers
description: Use when a body of work can be cut into many small slices that don't touch each other's files, such as a migration, a sweep over many modules or a batch of similar fixes, and you want each slice done and checked by its own short-lived worker, on rented machines where they are set up. Also use when a run of such workers has to be joined, stopped or cleaned up.
---

# Slice Workers: Many Small Slices, One Pull Request

## Default stance

Each slice has its own files, its own worker and its own machine. It isn't done until the repository's check passed there. One owner joins what passed into one pull request, and the full landing check runs once, on that. `tools/slice-workers/slice_workers.py` in this plugin holds the mechanics: run it, don't rebuild it by hand.

## Applicability gate

Use it when all three are true:

- There are at least five slices, or the local machine has no room for the checks.
- You can name each slice's files before it starts, and no file is in two slices.
- One command can tell whether a slice is good: the `check` in the repository's `slice_workers` settings, or the slice's own.

Otherwise do the work yourself, or plan lanes with `lane-planner`. A few slices cost more to cut, wait for and join than to do. Slices that need each other's changes are one piece of work, whatever their size.

The whole run is one lane of `lane-planner`, with one owner and one pull request. Before the first rented machine, run `resource-wall-preflight` for the provider's account and for the model's.

## The six steps

**1. Cut.** Write one file per slice: `name`, `files`, `brief`, `minutes`, and a `check` when the repository's isn't enough. `constants/examples/slice.example.json` is one.

- Give a slice the files of its tests too. A worker that can't add a test can't prove its work.
- A file that every slice would have to change, such as a registry or a lock file, belongs to none of them. Change it yourself before the run, or after the join.
- Write the brief as `dispatch-brief` says. The tool adds the allowed files, the check and the last failure. The worker sees only what the settings allow to be sent, so name nothing else.
- Start with one slice. Cut the others the same way only after it came back done and you read its change.

**2. Start.** `template make <place>` once, and again when the dependencies changed. Then `run <slice files>`. Every slice gets a machine of its own from the template. The next slice starts when a place is free.

**3. Check there.** The repository's one command picks the build, lint and tests of what changed and of what depends on it. The worker doesn't pick them. A lost machine, full memory, time over, zero tests and a check that didn't load are all "not done". Don't count such a slice as nearly done, and don't loosen the check to get it through.

**4. Join.** You own the pull request, and no worker opens one. On a fresh branch from the same base, `join <names, in order>`. It stops at a conflict and names both slices, and it lists what was left out and why. Settle the conflict yourself, or run the later slice again with the joined branch as its base. Read the whole change, then run the full landing check once and apply `verification-gates`. A slice's own check replaces neither.

**5. Delete the machines.** The tool does it at the end of each slice. Run `clean` after the join and after any run that was cut off, then `status`: it must name no machine.

**6. Keep the specifics in the repository.** Its commands, limits, prices and places belong in `slice_workers` in `.process/harness.json`, and what a worker should know about it in its agents file. Not in a brief you paste each time, and not in this skill.

## When to stop

Stop the run with one Ctrl-C, or an interrupt signal to it, and look yourself when any of these happens:

- Two slices fail for the same reason. The cause is in the base, the template or the check. Fix it there with `root-cause-first`, then run them again.
- A slice fails twice after all its tries. Do it yourself, or cut it differently.
- Slices keep asking for each other's files. The cut is wrong.
- The landing check is red after the join for a reason that no slice's check showed. Repair the repository's check before you start more.

`fleet-triage` is for a run that stalls across several machines and sessions.

## Named exceptions

- A slice with no files only checks something. It changes nothing and isn't joined.
- A slice that isn't done may still hold useful work on its branch, and its last commit says why it is unfinished. You may take it over by hand. Then it's your work, and your check.

## Escape hatch

A person may ask for fewer slices than five, or for one pull request per slice, for this run. Sending more files than the settings allow, or joining a slice that didn't pass, isn't yours to grant: ask.

## Red flags: you are failing this skill

- A worker opened a pull request, or two people join the same run.
- You read "not done" and joined the branch by hand without running its check.
- The landing check ran once per slice.
- `status` still names a machine, and you reported the run as finished.
- You wrote the repository's test command into twenty slice files.
