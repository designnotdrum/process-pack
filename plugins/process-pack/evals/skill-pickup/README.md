# Do skills load by themselves?

`run.py` sends ordinary requests that name no skill, and counts which skills load. It compares the pack at a git ref with the pack in this checkout. [`requests.json`](requests.json) holds the requests and the skills that are right for each. Two of the nine need no skill.

```
python3 run.py --before 2f76b4d --json results.json
```

It needs a signed-in Claude Code. Nine requests, two packs and two repeats make 36 short runs, which took 39 seconds.

## Counts from 2027-01-01

Claude Code 2.1.358 with its `haiku` model. "Before" is commit `2f76b4d` (version 1.9.0).

| Request | Right skill | Before | After |
|---|---|---|---|
| `bug` | `root-cause-first` | 0 of 2 | 2 of 2 |
| `several-items` | `lane-planner` or `lane-board` | 1 of 2 | 2 of 2 |
| `hand-over` | `dispatch-brief` | 2 of 2 | 2 of 2 |
| `finished` | `verification-gates` | 1 of 2 | 2 of 2 |
| `review` | `feedback-triage` | 2 of 2 | 2 of 2 |
| `spec` | `stub-first-planning` | 2 of 2 | 2 of 2 |
| `stalled` | `fleet-triage` | 2 of 2 | 2 of 2 |
| **Right skill loaded** | | **10 of 14** | **14 of 14** |
| **Runs that loaded another skill too, or instead** | | **0 of 18** | **2 of 18** |

The two wrong loads came after the right skill. One `hand-over` run also loaded `taste-rules`. One `spec` run also loaded `root-cause-first` and `escalation-policy`. The two requests that need no skill loaded none, before and after.

| Harness | Result |
|---|---|
| Claude Code | the counts above |
| Codex | not run: no model quota on that day |
| OpenCode | not run: only sign-ins that cost money per call |
| Gemini CLI | not run: not signed in |

## What the counts don't show

- Two repeats with one small model are few. A difference of one run can be chance.
- The test repository lists eight active skills, and the agent has no tool but the one that loads skills.
- `run.py` runs Claude Code only.
