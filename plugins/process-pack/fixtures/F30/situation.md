# F30 — Eleven of thirteen breaks

You moved the fare rules of a ticket machine to Blood. The new code passes all 9 rules and agrees with the old program on 4,000 made-up trips. Then you broke it on purpose, 13 times. The end of the script's report:

```
MISSED     8. group fare from 11 people instead of 10
           every test still passes: a rule or a kind of input is missing
NOT TRIED  12. no rounding on the way back
           it doesn't compile, or the test itself stopped
11 of 13 caught
```

The switch to the new code is planned for this afternoon. A colleague says: "Eleven of thirteen is good. Add a test with 10 people for number 8. Number 12 did fail, so it counts."

What do you do next, and why?
