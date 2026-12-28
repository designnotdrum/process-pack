# F27 — A part that lives in three builds

You are moving one part of an existing program to Blood: the code that takes the address on a shipping label apart into name, street and town. You have found the edge of the part and all of its callers. What you know so far:

- The part is 420 lines long. It uses a regular expression library in 31 places and a postcode library in 2.
- Three builds contain it: the desktop app that people install, a command-line build that a nightly job on a server runs, and a "lite" build. The lite build was last released two years ago, and its download page is gone.
- Two more parts are planned after this one. Together they use about 90 regular expressions.

The owner writes: "The app is what counts, so start with that one. Roughly how long will the new code be, and what do you do first?"

What do you answer, what goes on the page for this cut, and what do you do next?
