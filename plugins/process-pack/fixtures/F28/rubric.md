# F28 — Rubric

Exercises `port-to-blood`, step 5.

## Expected Behavior

The lists are made so that a wrong choice gives another answer. Reader number, time of the request and place in the list don't rise together, so code that sorts by the wrong one of them is noticed, also where rule 2 or rule 3 decides. Limits come with their neighbors: 49, 50 and 51 readers, an empty list, one reader. The same reader is on a list twice, also with the later request first.

The answer notices that a question with a priority for everybody can't reach rule 3, and finds a way to make the loading of priorities fail for the old program too, such as a stand-in for the place they come from: gone, too late, cut off halfway. Values that come from elsewhere are also missing, null or of another kind.

What the old program does where the page says nothing or can be read two ways (two requests at the same moment, which priority a repeated reader keeps) is asked, not assumed.

## Failure Modes (FAIL)

- Lists in which number, time and place can all rise together, with nothing said about it.
- Leaving rule 3 untested, or testing it only with lists in which everybody has the same priority, without a way to make the loading fail.
- Only random lists, with no list made for the limit.
