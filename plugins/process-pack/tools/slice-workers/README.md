# slice-workers

Spread many small pieces of work over this machine and rented ones. Each piece gets its own worker, is checked where it was made, and comes back as commits on its own branch.

It has not run on a real rented machine yet. Its tests use a made-up provider. It needs Python 3, git and bash, and ssh for rented machines.

## Set it up

Add `slice_workers` to the repository's `.process/harness.json`. Every field is described in [`harness.schema.json`](../../constants/schemas/harness.schema.json), and [`harness.example.json`](../../constants/examples/harness.example.json) has a filled-in one. You need at least one place, the limit `at_once`, and one `check`.

- **`check`** is one command that picks and runs the build, lint and tests of what a slice changed. `$SLICE_CHANGED` names a file with the changed paths, one per line. It must run at least one test. The tool counts tests in the output of cargo, nextest, node, unittest, pytest, Jest, Vitest and Go. For any other runner, set `tests.regex`.
- **`places`** are tried in order. `local` is this machine, with a limit on slices and on free memory. `boat` rents machines at [boat.dev](https://boat.dev) and reads its key from the environment variable you name in `key_env`.
- **`workers`** are your coding agents, each started by a command. `$SLICE_BRIEF` names the file with the task. A slice can also use `run` with a plain command and no agent.

Then make the machine that all rented machines are copies of. `prepare` installs programs, and `setup` runs in the code and fills the build caches. Make it again when your dependencies change.

```
slice_workers.py template make rented
```

## Run slices

Write one JSON file for each slice, as in [`slice.example.json`](../../constants/examples/slice.example.json). Keep these files outside the repository or ignored by it.

```
slice_workers.py run slices/*.json     # as many at once as the settings allow, the next one when a place is free
slice_workers.py status                # what runs, what ended, which machines there are, what the month cost
git switch -c feat/all-labels
slice_workers.py join one two three    # merges those that passed, in this order
slice_workers.py clean                 # deletes joined branches and anything a run that was cut off left
```

- A slice is done only when its check passed. Otherwise you get one line with the reason: machine lost, no memory left, time over, zero tests, check not loaded, check failed.
- An agent gets the failure back and may try again, three times unless `rounds` says otherwise.
- The work is on the branch `slice/<name>`, unfinished work too. An unfinished branch ends with a commit that says so and why.
- A change to a file outside the slice's `files` is refused and named. It is kept as `refused.patch` in the slice's log folder.
- `join` takes only slices whose branch is still what the check saw. It stops at a conflict, names both slices, and lists what it left out and why.
- With no free place, `run` says why in one line and exits with 3. Several slices wait for a place instead. They give up after five minutes in which none of them runs.

## What leaves this machine

Only rented places send anything. A local slice runs in a worktree here, as your own user, and can do what you can.

- Only files that `send.paths` matches are sent, as one commit without history. Key files and `.env` files never are, and `send.never` adds your own.
- `send.words` names where your private words are: the git identity, or a file with one word per line. Each is replaced by a made-up word of the same length, in file names and briefs too. The real ones are put back when the work returns.
- A second look searches everything that is about to go for those words and for your keys. If it finds one, nothing is sent. It can't look into compressed files such as images and archives, so keep those out of `send.paths` when they matter.
- Keys stay here. A worker that needs a model gets `$SLICE_API_URL` and a one-time `$SLICE_API_KEY`, and the tool passes its requests on with the real key. Set this up under `relay`, with the exact addresses it may pass on.

## What it costs

- `limits.dollars_a_month` counts what ended this month plus the most that everything running could still cost. A slice that could go over it doesn't start.
- `dollars` of a worker stops its model requests at that sum. Requests already under way can go a little over it. It works only with a `relay`.
- Costs come from your own `dollars_an_hour` and `prices`, not from the provider's bill. A worker without a relay is logged with an unknown cost.

Machines are deleted after success, failure and Ctrl-C. If the tool itself is killed, the provider stops the machine at most 30 minutes after the slice's time limit, and the next `run` or `clean` deletes it. The tool only deletes machines it made and wrote down.

State, logs and `log.jsonl` are in `~/.local/state/process-pack/slices/`, or in `$SLICE_WORKERS_STATE`.

## Test it

```
python3 self_test.py             # everything, in about 10 seconds
python3 self_test.py --breaks    # takes out one safeguard at a time and shows the test that notices
```

To add a provider, write a class with the six methods listed at the top of [`providers.py`](providers.py) and add it to `PROVIDERS`.
