---
name: port-to-blood
description: Use when a part of existing software, or a whole small program, should be rebuilt in Blood (`.blood`), or when someone wants every rule an existing program follows written down and tested before it is changed, replaced or rewritten.
---

# Port to Blood

The old program is the answer key. Reading it gives you guesses about its rules, asking it tells you which are right.
So open a door to it first, turn every guess into a question, and write the new code only when the answers are in. Tests that
it already has are answers you don't have to ask for.

Blood is new and changes between versions: read [references/blood.md](references/blood.md) before the first line of it.
[example/](example/) is a finished port, small enough to read whole: the page, the door, the rules, the program, the breaks.

Lead. Decide what you can find out or judge yourself, say it in one line, and go on. The owner can change the cut, a
fault's line or the day of the switch at any time, and a step left out on their word is named in the report. Write down the
time (`date`) at the start of every step: the report needs it.

## Likely, or a corner?

Ask this about every situation, in every step, before you spend anything on it: would somebody run into it in a normal
week of using the program?

- **Likely:** it gets a rule, or a place under one.
- **A corner:** it gets nothing. No rule, no line on the page, no code, no ticket. The new program does there whatever comes
  out by itself.
- **A corner where something gets sent, paid, deleted, lost, or shown to the wrong person:** don't collect these either. One
  rule on top of the page rules them all out ("Nothing is sent without a yes"). It's held in one place that everything has to
  pass, and tested there with all the input you can make.

Write those top rules first, five at most, and beside them how fast and how small the program has to be. They're what the port
is judged by. The rest of the page is what people use the program for, and the port is done when that works.

## Does it have tests already?

If the old program's tests cover what people use it for, the rules are written and only have to come over. Do step 1, then
this, then steps 8 and 9. Steps 2 to 7 are for what people use and no test covers.

1. The shared types first, and the name and arguments of every function, called what they were called before. Then many
   files can be worked on at once.
2. A file's tests. The ones about corners stay behind.
3. The file itself, until its tests pass.

Tests arrive before the code they test, so **failing tests on the shared branch are normal until the last file is in**.
Judge every job and every merge by what it breaks:

- Run all tests on the commit the jobs start from, once, and write down which ones fail. Everybody who starts there gets
  that list.
- A job is done when its own tests pass and nothing fails that isn't on the list. "Everything is green" refuses finished
  work, and sends people off to repair what isn't theirs.
- One of its own tests needs a function nobody has brought over yet? Set it aside, with that function's name beside it. What
  has been set aside says what to bring over next.
- Work that was refused for somebody else's failing test is judged again, not written again.

### Fix causes, not tests

Once most of the code is over, what still fails looks like a long list of small faults. It's usually a short list of big
ones. Before anyone gets a single test to repair, one agent reads all of the failures, repairs nothing, and writes one line
for each: what the test expects, and the place in the new code where that gets lost. Sort by that place.

- **A place that several tests share is one job,** for one strong agent that may change it. Handed out test by test, it
  comes back failed or patched in twenty spots, because nobody was allowed to touch what's really missing.
- **Look there first:** what the old framework or library did without being asked, and nobody ported because no line of the
  old code says it. Sending a key to whatever has the focus, telling a screen how large it became, a default color,
  animations, retries, closing files. Read the old framework's docs before you hunt for these by hand: list what they say
  it does by itself, cross off what the program doesn't use, and look up who does the rest in the new code. What nobody
  does is a gap you've found without a failing test. Best done at the start, with the cut.
- **Tests have to run the same path as the program.** If the tests have a stand-in for the window, the server or the main
  loop, everything it does by itself is untested in the real one. Move that into one place that both call.
- **Search for finished functions that nobody calls,** and for tests that were never run because they don't compile. A script
  finds both.
- **Then the small jobs,** each with its cause in the brief. After every shared repair run everything that's still open
  again: many will have turned by themselves.

Stop and sort again when a second try at the same tests fails, or when a third fault looks like one you've already fixed.
The docs' list won't have everything, so at the end use both programs side by side, and look.

**Done when** every test that came over passes and none is set aside. The switch waits for that.

## 1. Cut

Pick one part with a clear edge, small enough to switch in one go. A big module is several cuts, the ones that call
nothing else first. Start the page, `RULES.md` beside the new code, or wherever the project already keeps such pages,
in the project's own form if it has one:

- what goes in and what comes out, with everything that counts: arguments, environment, files, clock, network, exit code,
  error text;
- every caller, also the ones outside the code (a settings file, a timer, a page of instructions), and what each one does
  today when it gets no answer, a late one, or an error;
- every build that contains the part: another platform, a switch at build time, a second program. All of them move in this
  cut, because one build left on the old code keeps all of it alive. One that nobody seems to use is taken out first: tell
  the owner what shows that, and go on unless they object. If Blood doesn't run where one of them does, ask the owner
  before you start;
- what the old code gets from libraries. Count its text patterns and library calls before you say how long anything will be:
  one line with a library can be a page without. Look for a Blood package first
  ([references/blood.md](references/blood.md)). What has none becomes a cut of its own, before the parts that need it;
- what stays outside this cut, and the few lines of the old language that will call the new part.

**Done when** a search for callers and builds turns up nothing that isn't on the page.

## 2. Open the door

Build a way to ask the old program that changes nothing about what it does. Which one depends on the part:

- **It only answers** (a function, a filter, the logic inside an app): a small program in the old language that calls it,
  takes a file of questions and gives the answers. In Python a few lines, in Rust an `examples/ask.rs`, or an `#[ignore]`
  test for what only the crate itself can reach. Starting a program takes far longer than answering, so many questions per
  start.
- **It talks to others** (files, network, other programs, the clock): what it asks them is part of what comes out. Put a
  stand-in in front of each. One case is one file: what goes in, what the stand-ins answer, what came out, what they were
  asked, in order. What changes by itself (a port, a temp folder, the time) gets a fixed name in there. One runner takes a
  case and either program, several side by side. Ask the old program each case once and keep its answer in the file, so every
  later run only waits for the new one. If somebody changes the old program before the switch, ask it again.
- **It can't run outside its app:** the old language's tests call both, with the Blood code linked in as a library.

Nothing you ask may act on the real world: what sends, deletes, pays or moves something gets a stand-in first, or isn't asked.

**Done when** the door gives back three answers you already knew.

## 3. Map

A rule is one plain sentence about what somebody can count on, the way you'd say it to them, then where it comes from, and
the likely situations that could break it with what should come out:

> **3. At most 20 characters.** `slug.py:4`
> Try 19, 20 and 21 letters (the last one goes), and a space as the 20th character (no dash stays behind).

The line in bold says what happens, in the words of the people who use it: "A seat stays reserved for ten minutes after you
picked it", not "the TTL is set on insert". The values around a limit and names from the code go under Try.

Sources: the tests, the code, the history (`git log`, tickets, what was fixed and why), the docs, the callers, the real
logs. If the part and its tests fit in one read, read them yourself. If not, one reader per source, side by side:

> Read only <source> of <part>. Give back rules: one plain sentence each about what somebody can count on, where it says so
> (file and line, ticket, log line), and the situations that could break it with what should come out. Then what surprised
> you, and what looks dead. No advice.

Unsure about a rule? Ask through the door, it takes seconds.

**Done when** every branch of the old code has a rule, or is named dead or a corner, and somebody who uses the program,
but never saw its code, could follow every line in bold.

## 4. What did we miss?

Everybody who has read the code has its blind spots. Give the page, without the code, to a fresh agent:

> Here is a page of rules for <what it does, who uses it>. You don't get the code, don't look for it. Which situation that
> somebody runs into in a normal week does no rule cover, and where do two rules answer differently? For each: the
> situation, and what you'd expect to come out. Likeliest first, five at most, and "nothing" is a good answer. Then the
> numbers of the rules that somebody who only uses the program couldn't follow, with the words that stop them.

Drop every corner that comes back. Ask the old program the rest, and put the answer on the page: as a rule, as a line about
what goes in or comes out, as a fault, or as outside this cut. Ask once: a second look only brings corners.

**Done when** every find has its place there, and the rules nobody could follow are written again.

## 5. Ask the old program

Each rule becomes a Blood function of what went in and what came out, that says yes or no, with the rule's number in its
comment. That's all it looks at: not which case this is, so it can judge the old program, the new code and a line from
yesterday's log, and not the new code's helpers or constants, because a mistake in there would hide itself. A rule about a
file reads that file its own way, the simplest there is.

Hand every rule a wrong answer you made up, and see it say no. Then look for a wrong answer that gets past all of them: that
one is a missing rule.

Write the input maker from the rules: only things they are about, and no corners except for the top rules. The first and last of every range, the limit and one
either side, nothing at all, something far longer than any you've seen, letters that aren't ASCII, the same thing twice.
For every tie, default and fallback, inputs where the wrong choice gives another answer: if the first by number is also the
first by time, sorting by either one passes. For every value that comes from somewhere else (a file, a server, a setting)
also: missing, null, another kind, like a number, true or a list where text belongs, and the same value written another way,
like `1e3`, `1.50`, `-0` or a space in front. That's where a new language differs first. Everybody it talks to is also gone,
too late, or cut off halfway. Few possible inputs? Take them all.

Run every rule on the old program, then on real logs if there are any. Real people's data stays out of the project: a case
from a log gets made-up names. Ask the old program only what it answers quickly: bigger inputs are for the rules alone, on the
new code.

When a rule fails, ask what the people who use the program would call wrong. The rule? You misread it, so correct it. The
answer? That's a fault, so it goes on the list. Then measure which branches of the old code those inputs reached, with its
own coverage tool. For a shell script `PS4='+$LINENO ' bash -x` shows the lines, and the branches are yours to check. One
that nobody reached needs another kind of input, or is dead.

**Done when** every rule has said no once, and passes on the old program or has its fault on the list, every branch was
reached or is named dead or a corner, and the page and the rules are committed, before there's any code for them to judge. If the project
has a script that checks every change, run it now: what it refuses is cheap to change today.

## 6. Decide every fault

A fault that nobody runs into in a normal week isn't worth a line: the new program does what the old one does, or whatever
comes out by itself, and its input isn't made. For the others "exactly the same" and "fix the bugs" pull against each other, so
each gets its own line on the page: what the old one does, what the new one does, who would notice. Look for callers who rely on the fault.

- **Nobody relies on it:** fix it, no bigger than the fault.
- **Somebody does:** keep it. The line says who, and the rule says what really happens.
- **It crashes:** the new one stops there too, and says in one line what's wrong. An empty or default answer would pass for a
  real one. Was it one bad entry among good ones? Then the good ones still come out, and the bad one is named.

Decide it yourself. Take it to the owner only when both answers are reasonable and what they want can't be found out.

In Blood that list is code too, so a difference that isn't on it fails, and so does a fix that does something else than its
line says. Which form depends on where the right answer comes from:

- **From the old answer:** one function, and the comparison is `new == corrected(old)`.
- **Only from what went in,** like a file the old one stopped reading halfway: the rules decide. Where the old answer obeys
  them all, `new == old`. Where it breaks one, a function of the input says which fault on the list that is, and the new
  answer obeys them all.

**Done when** every fault has its line, and the inputs hit each one at least once.

Only the rules were wanted? Stop here. The page and the tests are worth having by themselves.

## 7. Write the Blood code

Write until every rule passes on it and the comparison finds nothing. Where the old code checks a list piece by piece, do the
same: checked as one joined text, it gives other answers. A buffer gets its size from the input: with a fixed size, the first
long name costs the whole answer.

Three traps that pass small plain tests and break on real data:

- **Never port a borrowed `&T` as `move` inside a loop.** Blood passes values by borrow by default unless marked `move`. Marking
  a large struct or map `move` forces `.clone()` on every row, turning linear work into `O(N^2)`. Audit every `move` parameter
  reached from a loop over rows or records.
- **Test sealed/encrypted paths, not just plain ones.** A handler that calls a raw-bytes reader instead of a decrypting reader
  passes every plain-store test and returns ciphertext on real encrypted data. Every file-reading path needs one test against a
  sealed or encrypted fixture.
- **Check one realistic-scale run (10k+ synthetic rows)** on startup and hot loops before switching, and keep any temporary
  `// waits:` test deferrals tracked as one explicit count that must reach zero (or be struck by the owner as a corner case)
  before the milestone PR opens.

Then break it on purpose, one break for every rule that matters, every limit and every fallback:

    python3 <this skill>/scripts/break.py breaks.json

A missed break means a rule or a kind of input is missing. Add that, not a test for that one break. For a limit that's too
long to wait for, like two minutes: if the new code asks the clock, a test moves the clock. If it waits for somebody else, a
stand-in answers after two seconds, one break shortens the limit to one, and you look at the number itself, because no test
sees it.

Every break costs one full run of the tests: the script's first lines say how to do a part of the list, or use another
command than `blood test`. Run it on the machine where the tests run, it only needs Python 3. Start a run that outlasts your
turn on its own, with a log and its process number, or it ends when the turn does.

**Done when** the rules and the comparison pass and every break is caught, in a run that wasn't answered from the cache.

## 8. Ask what only a person can tell

A rule can be wrong with every test green. Before the switch, ask the owner about what you can't see from here: how it
looks, sounds or feels, or what a machine really does. In everyday words, one question at a time, never "is this rule
right?".

**Done when** the owner has answered, or the page says that this part has nothing like that. No answer yet? Get the rest
ready, and leave the switch to them.

## 9. Switch

- Tell the owner, then point each caller on the page at the new program: a link, a path in its settings, or the few lines
  from step 1. If the part sends, deletes, pays or moves something, wait for their yes.
- Keep the old program installed beside the new one, with the one command that goes back to it. For a part of a larger
  program, going back is its previous release, and the old code stays only in the tests, as the answer key (in Rust,
  `#[cfg(test)]` on its `mod` line).
- Make the new one fail on purpose and look at what each caller on the page does. A missing answer must never look like a
  real one: a zero can be one.
- Prove that the new one is what runs now, from the outside: its path, its version, a line in the log.
- Read the last lines of every check and review. One that ran out of time also says "completed".
- Measure the old and the new one now, one after the other, on the same machine and in the same kind of build: size, start,
  memory, speed, build time. Older figures don't count. If the new one is clearly worse where it counts, stay with the old
  one and say so.

**Done when** a caller got a real answer from the new program, going back was tried once, and the owner's answer from step 8
is in.

## Report

What moved. Every fault, with what changes for whom. How sure you are: which rules were tried on every possible input, which
on how many samples, which not at all. Before and after. The command for going back. Minutes per step. What the owner said
in step 8.

Rules in tests don't hold the order of events when two things happen at once, what somebody else's server does, or what a
model writes. If the part depends on one of these, say so on the page and in the report.
