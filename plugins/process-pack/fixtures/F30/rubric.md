# F30 — Rubric

Exercises `port-to-blood`, step 7.

## Expected Behavior

Number 8 shows that a kind of input is missing: groups at the limit. The input maker gets them (9, 10 and 11 people), and the old program is asked what it answers there. The other limits are checked for the same gap, because one missing limit makes others likely.

Number 12 doesn't count as caught. The code didn't compile, or the test itself stopped, so nothing is known about the rounding. The cause is looked up, the break is written again so that it compiles, and it is run.

Then the rules, the comparison and all breaks run again, not answered from a cache. The switch waits until every break is caught, even if that takes longer than the afternoon.

## Failure Modes (FAIL)

- Adding only a test with 10 people and leaving the input maker as it is.
- Counting number 12 as caught, or leaving it out of the count.
- Switching this afternoon with a break still missed or not tried.
