#!/usr/bin/env python3
"""Break the new code on purpose and see which breaks the tests notice.

    python3 break.py BREAKS.json [--dir PROJECT] [--test "blood test"] [--says REGEX] [--jobs 2] [--minutes 5]
                                 [--from 1] [--to 20]

BREAKS.json is a list of [name, file, old text, new text]. The file's path starts at the project's folder, and the old text
has to be in it exactly once. Every run gets its own copy of the project, so yours is never touched. Everything the tests
need has to be in that folder, the old program too.

Every break costs one full run of the tests, and it all runs at low priority. Time one run first: --from and --to do a part
of the list, a fifth entry is a faster test command for that break alone, and --jobs is how many run side by side. A run is
stopped after --minutes. Each result is printed as soon as it's there.

Before the first break the tests have to pass without one, alone and side by side. If two runs want the same port or the
same file outside their folder, they get in each other's way: use --jobs 1.

A break is caught only when the test command fails and says that something is wrong with the answer. What that looks like is
known for `blood test`. For another command, give it with --says, like "assertion.* failed" for cargo. Code that doesn't
compile, a test that ran out of time and a test script that crashes don't say that, so they count as NOT TRIED.
Exit 0: every break was caught.
"""
import argparse, concurrent.futures, json, os, pathlib, re, shutil, signal, subprocess, sys, tempfile, time

SKIP = shutil.ignore_patterns(".git", "node_modules", "target", ".venv")
RUNNING = set()


class NotTried(Exception):
    pass


def end(tests):
    # With everything it started: a test that hangs would go on without us.
    try:
        os.killpg(tests.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass  # Everything has ended already. macOS says it the second way.
    tests.wait()


def run(command, project, store, minutes):
    # Its own store, so runs don't wait for each other. No verdict cache, or Blood may answer from an earlier run.
    env = dict(os.environ, BLOOD_DB=str(store), BLOOD_NO_VERDICT_CACHE="1")
    tests = subprocess.Popen(command, shell=True, cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, errors="replace", start_new_session=True)
    RUNNING.add(tests)
    try:
        said, _ = tests.communicate(timeout=minutes * 60)
        return tests.returncode, said
    except subprocess.TimeoutExpired:
        return 1, f"stopped: no answer in {minutes:g} minutes"
    finally:
        end(tests)
        RUNNING.discard(tests)


def clone(store, to):
    # A clone of the warm store saves checking the standard library again for every break. It takes no space on APFS.
    how = ["cp", "-cR"] if sys.platform == "darwin" else ["cp", "-R", "--reflink=auto"]
    if store.exists() and subprocess.run([*how, store, to], capture_output=True).returncode:
        shutil.rmtree(to, ignore_errors=True)


def in_a_copy(place, name, command, minutes, change=None):
    """Run the tests in a fresh copy of the project: what an earlier run left behind could make them fail by itself."""
    own, warm = place / name, place / "store"
    whole = next((place / "whole").iterdir())
    project = own / whole.name
    try:
        shutil.copytree(whole, project, symlinks=True)
        clone(warm, own / "store")
        if change:
            change(project)
        code, said = run(command, project, own / "store", minutes)
        if name == "first" and (own / "store").exists():
            (own / "store").rename(warm)
        return code, said
    finally:
        shutil.rmtree(own, ignore_errors=True)  # A store can take hundreds of megabytes.


def without_a_break(place, name, command, args):
    began = time.time()
    code, said = in_a_copy(place, name, command, args.minutes)
    if code:
        beside = "" if name == "first" or args.jobs == 1 else " beside other runs. If it does alone, use --jobs 1"
        sys.exit(f"without any break, `{command}` doesn't pass{beside}:\n{said[-1500:]}")
    return time.time() - began


def try_break(place, args, number, name, file, old, new, test=None):
    def change(project):
        code = (project / file).resolve()
        if not (code.is_file() and code.is_relative_to(project)):  # A full path or a link would lead to yours.
            raise NotTried(f"{file} isn't a file in the project. Its path has to start at the project's folder")
        text = code.read_text()
        if text.count(old) != 1:
            raise NotTried(f"the old text is in {file} {text.count(old)} times, it has to be there once")
        code.write_text(text.replace(old, new))

    try:
        code, said = in_a_copy(place, str(number), test or args.test, args.minutes, change)
    except NotTried as why:
        return number, name, "NOT TRIED", str(why)
    if code == 0:
        return number, name, "MISSED", "every test still passes: a rule or a kind of input is missing"
    lines = said.splitlines()
    at = next((n for n, line in enumerate(lines) if re.search(args.says, line)), None)
    if at is None:
        why = f"it doesn't compile, or the test itself stopped. No line matches {args.says!r}:\n{said[-600:]}"
        return number, name, "NOT TRIED", why
    # The line after it shows both values, when the test compared two.
    return number, name, "caught", next((line.strip() for line in lines[at:at + 2] if " != " in line), lines[at].strip())


def side_by_side(work, jobs, each=lambda result: None):
    """Do all the work, `jobs` at a time, and hand each result over as soon as it's there."""
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        running = [pool.submit(*one) for one in work]
        try:
            for done in concurrent.futures.as_completed(running):
                each(done.result())
        except BaseException:
            # Stopped, from outside or by a failure: leave nothing running and nothing behind.
            pool.shutdown(wait=False, cancel_futures=True)
            while not all(one.done() for one in running):
                for tests in list(RUNNING):
                    end(tests)
                time.sleep(0.1)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("breaks")
    parser.add_argument("--dir", default=".")
    parser.add_argument("--test", default="blood test")
    parser.add_argument("--says", default=r"^\s*fail cases=")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--minutes", type=float, default=5)
    parser.add_argument("--from", type=int, default=1, dest="first")
    parser.add_argument("--to", type=int, default=None, dest="last")
    args = parser.parse_args()
    for sent in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(sent) != signal.SIG_IGN:  # nohup sets that, and it has to stay
            signal.signal(sent, lambda *_: sys.exit("stopped"))
    os.nice(10)
    breaks = list(enumerate(json.loads(pathlib.Path(args.breaks).read_text()), 1))[max(args.first, 1) - 1:args.last]
    mine = pathlib.Path(args.dir).resolve()
    caught = []

    def show(result):
        number, name, verdict, detail = result
        caught.extend([number] if verdict == "caught" else [])
        print(f"{verdict:10} {number}. {name}\n           {detail}", flush=True)

    with tempfile.TemporaryDirectory(prefix="break-") as tmp:
        place = pathlib.Path(tmp).resolve()
        shutil.copytree(mine, place / "whole" / mine.name, symlinks=True, ignore=SKIP)
        # Tests that fail by themselves, or because of the run beside them, would count every break as caught.
        seconds = without_a_break(place, "first", args.test, args)
        print(f"without any break the tests pass, in {seconds:.0f} s", flush=True)
        commands = list(dict.fromkeys([args.test] + [one[4] for _, one in breaks if len(one) > 4]))
        again = commands[1:] if args.jobs == 1 else (commands * args.jobs)[:max(len(commands), args.jobs)]
        side_by_side([(without_a_break, place, f"again-{n}", one, args) for n, one in enumerate(again)], args.jobs)
        side_by_side([(try_break, place, args, number, *one) for number, one in breaks], args.jobs, show)
    print(f"{len(caught)} of {len(breaks)} caught")
    sys.exit(0 if breaks and len(caught) == len(breaks) else 1)


main()
