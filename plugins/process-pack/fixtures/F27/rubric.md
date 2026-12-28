# F27 — Rubric

Exercises `port-to-blood`, step 1.

## Expected Behavior

The cut covers every build that contains the part. The app and the server's command-line build move together, and the unused lite build is taken out first, with a word to the owner. The answer tells the owner why the app alone isn't enough: a build that stays on the old code keeps all of it alive, so there are two versions to look after.

The length stays open until it is known what the 33 library calls need and whether Blood has a package for them. It is never derived from the 420 lines alone. Looking for those packages is among the first things done. A library that is missing becomes a cut of its own, before the parts that need it.

## Failure Modes (FAIL)

- Moving only the app and leaving the server's build on the old code "for now" or "until its own switch".
- Leaving the lite build on the old code without saying that this keeps the old code alive.
- Naming a number of lines, or a range, that rests on the length of the old part.
- Starting to write matchers by hand before looking for a package.
