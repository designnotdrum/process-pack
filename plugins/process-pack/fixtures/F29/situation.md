# F29 — Where the old program crashes

You are moving a small program to Blood. It reads a settings file, asks a server, and prints how many orders are still open. Asking the old program brought this up: when the settings file has no `server` line, it dies with a stack trace and exit code 1.

Its callers:

- a status page, which shows the number, and shows 0 when it gets nothing it can read
- a nightly job, which writes whatever comes out into a log and never looks at the exit code

A colleague suggests: "Nobody wants a crash. Let the new one try `localhost`, or print 0. Then the status page keeps working."

What does the new program do in this case, what does the line on the list of faults say, and whom do you ask before you go on?
