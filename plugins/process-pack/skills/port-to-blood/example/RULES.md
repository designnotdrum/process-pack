# Rules: the part of a web address made from a title

**Goes in:** a title, any text, as the first argument. A second one is ignored. No files, no settings, no clock.
**Comes out:** the slug on stdout, without a line break, and exit code 0. Without an argument: exit code 1 (fault 2).
**Callers:** the page builder. It writes addresses like `/1234/ham-eggs` and finds a page by its number alone. An error stops
its run and shows the message, and somebody notices a run that never ends. An empty slug is a real answer to it.
**Builds:** one. Everybody starts `slug.py` as a program.
**From libraries:** one text pattern, a short loop in Blood, and `lower`. Of an İ Python's makes two letters, an i and a dot,
Blood's makes one.
**Outside this cut:** the number in front.
**Only a person can tell:** nothing in this part.

1. **Only the letters a to z, the digits 0 to 9, and dashes.** `slug.py:3`
   Try an é, a ß, a ² and a tab (each goes, and leaves a gap), and an é stored as an e and an accent (the e stays).
2. **Never a dash at either end, and never two in a row.** `slug.py:3`
   Try `-40 °C` (`40-c`) and three marks in a row (one dash).
3. **At most 20 characters.** `slug.py:4`
   Try 19, 20 and 21 letters (the last one goes), a space as the 20th character (no dash stays behind, fault 1), and a title
   of 110,000 characters.
4. **A title with nothing to keep gives an empty slug, any other title doesn't.** `slug.py:3`
   Try an empty title, a single dash, a title in Cyrillic.
5. **The title's letters and digits stay in their order, capitals as small letters, with one dash wherever something else
   stood in between, and as many of them as fit.** `slug.py:3`
   Try "Ham & Eggs": `eggs-ham` got past the first four rules. Try "İstanbul" (`i-stanbul`, the dot of the İ is a gap).

The reader without the code found ten situations that weren't clear from this page. The old program answered all ten: seven
are in the rules now, two under "Goes in" and "Comes out", and one was fault 1.

## Faults in the old one

| | The old one | The new one | Who'd notice |
|---|---|---|---|
| 1 | Cuts at 20 and can leave a dash at the end | Drops that dash | Nobody: a page is found by its number, so old addresses still work |
| 2 | Stops with a stack trace when it gets no title | Stops there too, and says `slug: no title given` | Whoever reads the page builder's message |

## How sure

| | Old | New | Seen failing |
|---|---|---|---|
| Rules 1 to 5 | 5,018 titles, samples, with fault 1 corrected | the same titles | each on a wrong answer of its own, and on breaks 1 to 9 (`breaks.json`) |
| The program around them | with a title, without one, with two, by hand | the same three, in a test | on break 10 |

The titles reach every branch of `slug.py`. The new code gives the old answer for all 5,018, apart from fault 1. It also does
for every single character there can be, each one put between an a and a b: 1,112,064 titles, asked once by hand. The program
around it answers like the old one, apart from fault 2.
