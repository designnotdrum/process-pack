# Blood, as far as a port needs it

Tried with 0.0.24 and 0.0.25 at the end of December 2026. Where the compiler says something else, the compiler is right.

## Before you write any

- Does the project have Blood code already? Then its compiler and its version count, and the next two points don't.
- The compiler is `blood` on the PATH, or else `~/.blood/bin/blood`: `export PATH="$HOME/.blood/bin:$PATH"`. Neither there?
  Download `https://raw.githubusercontent.com/anomalyco/blood/HEAD/tools/install/install.sh`, read it, run it with `sh`. It
  writes to `~/.blood` and nowhere else.
- There's a new version nearly every day, and the default can be an old one that another project needs. `blood toolchain
  list` shows what's installed, `blood toolchain install 0.0.25` puts another one beside it. Leave the default alone. Make
  `package.blood` first, then pin the newest in it: `~/.blood/toolchains/v0.0.25/blood toolchain use 0.0.25`. In that folder
  every other `blood` then switches to it by itself.
- Its own skill is `share/skill/SKILL.md` beside the compiler (`~/.blood/toolchains/v0.0.25/share/skill/`), with every
  signature of the standard library in `std.sig` there. `blood guide <topic>` prints the rest (`testing`, `effects`,
  `packages`, `ffi`, `traps`). Grep `std.sig` for a name before you use it: guesses from other languages are mostly wrong.
  Inside a package, `blood show std.json.Value` prints what a type is made of.
- **Look for a package before you write what a library did.** Blood's own makers ship dozens, all listed in `pkg.sig` beside
  `std.sig`: `regex`, `csv`, `toml`, `xml`, `zip`, `http`, `pg`, `bsqlite` and more. `blood pkg add regex` adds one at your
  compiler's version, and `package.lock` pins what came. What a package can and can't do is in its `README.md`, under
  `pkg/<name>/` in Blood's repository.
- `regex` takes patterns as Rust's library writes them, and knows letters and digits of every script. One trap: `find` takes
  the longest alternative, so `a|ab` on "ab" gives 0..2. Rust and Python give 0..1, and so does `captures`. It refuses what
  Rust refuses too, like `(a)\1` and `a(?=b)`: for those there's `regex.compile_pcre(pattern)`, and
  `regex.needs_pcre(pattern)` says which one a pattern needs.
- A refused line usually comes with the right spelling in its hint. Write a little, `blood check`, go on.
- Leave the cache where it is, in `~/.cache/blood`. Blood refuses one inside the checkout, so if you can't write there, point
  `BLOOD_DB` at a temp folder outside it, one per package. With a shared one, `blood build` in the second folder builds the
  first package, says `ok`, and only warns.
- `blood build . -o slug` needs an `entry: "slug.main"` in `package.blood`. That's a release build, with `--dev` it's the
  quick one.
- Give the package its own folder. One symlink anywhere in it, and nothing loads.

## Tests

- **A test that starts a program or reads a file has to run natively, and a native test gets no `std.Tape`.** So it makes its
  own: `std.tape.fresh(seed)` in a loop (`example/titles.blood`).
- A test that takes a `std.Tape` runs in Blood's own machine, can't start programs, and runs **8 cases** unless you ask for
  more (`--trials`, `--seeds`, `--fuzz 30s`). In exchange it shrinks a failing input. A loop over thousands of cases that
  shows the shortest failing input does nearly the same, and works for both sides.
- A test is stopped after 30 s and counts as failed. `blood test --timeout 100` gives it longer, `-k TEXT` runs one by name.
- `assert a == b` shows both values when it fails. `std.test.assert_eq("label", a, b)` shows only the label.
- `BLOOD_NO_VERDICT_CACHE=1 blood test` really runs everything. Without it, a test whose Blood code didn't change can be
  answered from an earlier run: look for `cached=` in the last line. Use it for the run you report.
- `refused=` in the last line means it didn't compile, so nothing was tested.
- Hand a list of questions to the old program in a file. An argument list has a limit, and a pipe can fill up on both sides.
- **Blood brings stand-ins:** `std.sys.MemFs` for files, `Env.Test` for arguments and settings, `Stdio.Capture` for what gets
  printed, and `Clock.Test`, a clock that the test moves by hand. `provide { … } { … }` puts them in place, and every block
  starts fresh (`share/skill/examples/memfs.blood`). For anything else, write a `layer` of your own (`blood guide effects`).
- A test can't call `main`. Let `main` call one function that does everything, and test that one: `run` in
  `example/slug.blood`.

## In the code

- A program is `pub fn main() -> u8`, and the number it returns is the exit code. `std.sys.Env.arg(0)` is the first argument,
  not the program's name. `example/slug.blood` has both, and an error message.
- **`??` also swallows "wrong kind".** `cursor.str_or("cost", "none")` gives the default for missing and null, and refuses a
  number. With `?? "none"` after it, the number silently becomes "none" too. Catch `std.json.Bad` and answer it.
- `requires` and `ensures` are checked while the program runs. They aren't a proof for all inputs.
- Blood stops (a trap) on overflow, a bad index and a broken `requires`. A program then ends with exit code 101. A library
  returns zero and sets `blood_last_trap_code()`, without stopping the app around it: the caller has to look, because zero
  can be a real answer.
- `lower` and `upper` give one letter for one letter: `İ` becomes a plain `i`, `ß` stays `ß`. Python, Rust and JavaScript
  make two of each: an `i` with a dot behind it, and `SS`.
- Text is bytes in UTF-8, as in Rust and Go: `len` and slices count bytes, and a slice through the middle of a letter is a
  trap. Python, JavaScript, Java and Swift count something else, so a limit like "20 characters" needs a rule with letters
  that aren't ASCII.
- TLS and cryptography in Blood's packages aren't audited yet. For a program that carries secrets over HTTPS, keep that
  part in the old language or hand it to `curl`, and say so on the page.

## Linked into an app

`blood build <package> --emit staticlib --emit-header out.h -o lib.a`, with `@export` functions that `package.blood` admits
under `ffi: Ffi { symbols: ["prefix_*"] }`. State goes in a `@repr(C)` struct that's passed as `mut`. Needs macOS 15 on Apple
Silicon, or Linux.
