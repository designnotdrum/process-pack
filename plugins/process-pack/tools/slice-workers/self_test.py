#!/usr/bin/env python3
"""Tests slice_workers.py with a made-up provider and made-up agents. No network, no rented machine, no model.

  self_test.py             runs every test
  self_test.py NAME ...    only the tests whose names hold one of these
  self_test.py --breaks    takes out one piece of the tool at a time, in a copy, and shows the test that notices

A machine of the made-up provider is a folder that is its home folder, and its commands run here in bash.
"""
import concurrent.futures
import http.server
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import providers  # noqa: E402
import slice_workers as tool  # noqa: E402

CLOUD = Path(os.environ.get("FAKE_CLOUD", "/nonexistent"))
NAME, MAIL, SECRET = "Quentin Zumwalt", "quentin@zumwalt.example", "Frobnitz"        # made up, like everything here


class Fake:
    def __init__(self, key, folder):
        assert key == "provider-key"

    @staticmethod
    def note(text):
        with open(CLOUD / "calls", "a") as out:
            out.write(text + "\n")

    def create(self, seconds, options, template=None):
        if (CLOUD / "full").exists():
            raise providers.Refused("the provider has no machine")
        name = f"m{time.time_ns()}{os.getpid()}"
        if template:
            shutil.copytree(CLOUD / template, CLOUD / name, symlinks=True)
        else:
            (CLOUD / name).mkdir()
        (CLOUD / name / "vmstat").write_text("oom_kill 7\n")
        self.note(f"create {name} {int(seconds)} {template or '-'}")
        time.sleep(float(os.environ.get("FAKE_SLOW", 0)))
        return name

    def reach(self, id_):
        if (CLOUD / "unreachable").exists():
            raise providers.Refused("the machine doesn't answer")
        if (CLOUD / "odd-answer").exists():
            raise KeyError("hostKey")

    def command(self, id_, script, port=None):
        home = CLOUD / id_
        if (home / "gone").exists() or not home.exists():
            return ["bash", "-c", "exit 255"]
        return ["env", "-i", f"HOME={home}", f"PATH={os.environ['PATH']}", "bash", "-c", script]

    def stop(self, id_):
        self.note(f"stop {id_}")

    def delete(self, id_):
        if (CLOUD / "no-delete").exists():
            raise providers.Refused("the provider doesn't answer")
        self.note(f"delete {id_}")
        time.sleep(float(os.environ.get("FAKE_SLOW", 0)))
        shutil.rmtree(CLOUD / id_, ignore_errors=True)


CHECK = """#!/bin/bash
# The made-up repository's one command: looks at what changed and runs the tests of it.
cat "$SLICE_CHANGED"
if grep -rq BROKEN src; then echo "1 passed, 1 failed"; exit 1; fi
n=$(grep -c ^src/ "$SLICE_CHANGED"); echo "$n passed"
"""


class World:
    """A made-up repository with its settings, its state folder and its cloud, in a new temporary folder."""

    def __init__(self, folder):
        self.top, self.repo, self.cloud, self.state = folder, folder / "repo", folder / "cloud", folder / "a state folder"
        for path in (self.repo / "src", self.repo / "docs", self.repo / ".process", self.cloud):
            path.mkdir(parents=True)
        self.env = {**tool.clean_env(), "FAKE_CLOUD": str(self.cloud), "SLICE_WORKERS_STATE": str(self.state), "HOME": str(folder),
                    "PROVIDER_KEY": "provider-key", "MODEL_KEY": "model-key-123", "GIT_CONFIG_NOSYSTEM": "1"}
        self.git("init", "-qb", "main")
        for name, value in (("user.name", NAME), ("user.email", MAIL), ("commit.gpgsign", "false")):
            self.git("config", name, value)
        self.write("src/a.txt", "one\n")
        self.write("src/b.txt", "two\n")
        self.write("src/words.txt", f"By {NAME}, {MAIL}. FROBNITZ frobnitz_id QuentinZumwalt quentin_zumwalt\n")
        self.write(f"src/{SECRET}.txt", "named\n")
        self.write("docs/private.md", "private plan\n")
        self.write("src/service.pem", "a key\n")
        self.write("src/picture.bin", b"\xff\xfe\x00\x01")
        self.write("check.sh", CHECK)
        (folder / "words").write_text(SECRET + "\n")
        self.settings = {
            "check": "bash check.sh", "limits": {"at_once": 4, "dollars_a_month": 10},
            "send": {"paths": ["src/**", "check.sh"], "words": [{"git_identity": True}, {"file": str(folder / "words")}]},
            "places": [{"name": "here", "kind": "local", "at_once": 2},
                       {"name": "cloud", "kind": "fake", "at_once": 3, "key_env": "PROVIDER_KEY", "dollars_an_hour": 0.1, "setup": "touch ~/warm"}],
            "workers": {"agent": {"command": "bash \"$SLICE_BRIEF.sh\"", "rounds": 2}}}
        self.save()
        self.git("add", "-A")
        self.git("commit", "-qm", "start")

    def write(self, path, data):
        (self.repo / path).write_bytes(data if isinstance(data, bytes) else data.encode())

    def save(self):
        self.write(".process/harness.json", json.dumps({"version": "1.0", "pack_version": "1.9.0", "level": 0, "slice_workers": self.settings}))

    def git(self, *arguments, ok=True):
        done = subprocess.run(["git", "-C", str(self.repo), *arguments], capture_output=True, text=True, env=self.env)
        assert done.returncode == 0 or not ok, done.stderr
        return done.stdout.strip()

    def slice(self, name, files=("src/a.txt",), run="echo more >> src/a.txt", **more):
        row = {"name": name, "files": list(files), "minutes": 1, **({"run": run} if run else {}), **more}
        path = self.top / f"{name}.json"
        path.write_text(json.dumps(row))
        return str(path)

    def start(self, *arguments, **env):
        return subprocess.Popen([sys.executable, str(HERE / "self_test.py"), "--as-tool", *arguments], cwd=self.repo, text=True,
                                env={**self.env, **env}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)

    def tool(self, *arguments, expect=None, **env):
        process = self.start(*arguments, **env)
        said = process.communicate(timeout=50)[0]
        assert expect is None or process.returncode == expect, f"exit {process.returncode}, not {expect}: {said}"
        return said

    def template(self):
        self.tool("template", "make", "cloud", expect=0)

    def there(self, name, **more):
        """Runs one slice on the made-up cloud and returns what the tool said."""
        return self.tool("run", self.slice(name, **more), "--place", "cloud")

    def log(self):
        return [json.loads(line) for path in self.state.glob("*/log.jsonl") for line in path.read_text().splitlines()]

    def calls(self):
        return (self.cloud / "calls").read_text().splitlines() if (self.cloud / "calls").exists() else []

    def machines(self):
        return [path for path in self.cloud.iterdir() if path.is_dir()]

    def show(self, name, path):
        return self.git("show", f"slice/{name}:{path}")

    def changed(self, name):
        return self.git("diff", "--name-only", "main", f"slice/{name}").split()


def has(text, *parts):
    for part in parts:
        assert part in text, f"{part!r} isn't in: {text}"


def wait_for(what, seconds=15):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "waited in vain"
        time.sleep(0.05)


# Point 1: a slice.

def test_1_slice(w):
    has(w.tool("run", w.slice("one"), expect=0), "one: done. here", "slice/one at")
    assert w.show("one", "src/a.txt") == "one\nmore" and w.changed("one") == ["src/a.txt"]
    assert w.git("status", "--porcelain") == "" and w.git("rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert w.git("worktree", "list").count("\n") == 0
    w.tool("run", w.slice("locked", run="git worktree lock .; echo more >> src/a.txt"), expect=0)
    assert w.git("worktree", "list").count("\n") == 0, "a worktree stayed"
    has(w.tool("run", w.slice("one"), expect=2), "slice/one is there already")
    has(w.tool("run", w.slice("two"), "--base", "slice/one", expect=0), "two: done")
    assert w.show("two", "src/a.txt") == "one\nmore\nmore"
    has(w.tool("run", w.slice("bad", colour="red"), expect=2), "unknown entry colour")
    has(w.tool("run", w.slice("x1", files=["src/*"]), w.slice("x2", files=["src/b.txt"]), expect=2), "x1 and x2 may both change src/b.txt")
    w.settings.pop("check")
    w.save()
    has(w.tool("run", w.slice("unchecked"), expect=2), "no check")


# Point 2: places.

def test_2_places(w):
    has(w.tool("run", w.slice("none"), "--place", "cloud", expect=3), "cloud: has no template yet")
    w.template()
    w.settings["places"][0]["leave_free_gb"] = 10**6
    w.save()
    has(w.tool("run", w.slice("away"), expect=0), "away: done. cloud")
    (w.cloud / "full").touch()
    said = w.tool("run", w.slice("nowhere"), expect=3)
    has(said, "here: needs 1e+06 GB of free memory", "cloud: the provider has no machine")
    assert said.count("\n") == 1, said
    w.settings["places"].reverse()
    w.settings["places"][1].pop("leave_free_gb")
    w.save()
    has(w.tool("run", w.slice("second"), expect=0), "second: done. here")
    has(w.there("open", files=["docs/private.md"], run="true"), "docs/private.md may not be sent")


# Point 3: who does the work.

def test_3_worker(w):
    w.settings["workers"]["agent"]["command"] = (
        "cat \"$SLICE_BRIEF\" >> ../seen; if grep -q 'last try' \"$SLICE_BRIEF\"; then echo good > src/a.txt; else echo BROKEN > src/a.txt; fi")
    w.save()
    w.template()
    said = w.there("agent", run=None, brief="Make a.txt good.")
    has(said, "agent: done")
    assert w.show("agent", "src/a.txt") == "good"
    w.settings["workers"]["agent"]["command"] = "cp \"$SLICE_BRIEF\" src/a.txt; echo BROKEN >> src/a.txt"
    w.save()
    has(w.there("told", run=None, brief="Make a.txt good."), "told: NOT DONE, the check failed, exit 1")
    has(w.show("told", "src/a.txt"), "Make a.txt good.", "  src/a.txt", "  bash check.sh", "The last try isn't done: the check failed", "1 passed, 1 failed")
    has(w.tool("run", w.slice("short", run=None), expect=2), "an agent needs a brief")


# Point 4: what is sent.

def everything(folder):
    """All bytes and names in a folder, with Git's own files unpacked."""
    out = []
    for git in folder.rglob(".git"):
        for line in subprocess.run(["git", "-C", str(git.parent), "cat-file", "--batch-all-objects", "--batch"], capture_output=True).stdout.splitlines():
            out.append(line)
    for path in folder.rglob("*"):
        out += [str(path.relative_to(folder)).encode(), path.read_bytes() if path.is_file() else b""]
    return b"\n".join(out)


def test_4_sent(w):
    w.template()
    keep = f"cp -r ~ {w.top}/copy; env > {w.top}/copy/environment; "
    run = keep + f"sed -i 's/named/named by {SECRET}/' src/{SECRET}.txt; cat src/words.txt >> src/{SECRET}.txt"
    has(w.there("quiet", files=[f"src/{SECRET}.txt"], run=run, brief=f"For {NAME}"), "quiet: done")
    there = everything(w.top / "copy")
    for word in (NAME, MAIL, SECRET, "QuentinZumwalt", "quentin_zumwalt", "provider-key", "model-key-123", "private plan", "a key"):
        assert word.lower().encode() not in there.lower(), f"{word} was sent"
    has(there.decode(errors="replace"), "src/picture.bin", "one", "check.sh")
    assert "private.md" not in str(there) and "service.pem" not in str(there) and "harness.json" not in str(there)
    back = w.show("quiet", f"src/{SECRET}.txt")
    has(back, f"named by {SECRET}", NAME, MAIL, "FROBNITZ frobnitz_id QuentinZumwalt quentin_zumwalt")
    assert w.changed("quiet") == [f"src/{SECRET}.txt"]


def test_4_second_look(w):
    w.template()
    before = len(w.calls())
    for name, data in (("binary", b"\xff\xfe " + SECRET.encode()), ("wide", b"\xff\xfe" + SECRET.encode("utf-16-le")), ("key", b"provider-key")):
        w.write("src/extra", data)
        w.git("add", "-A")
        w.git("commit", "-qm", name)
        has(w.there(name), "nothing was sent")
    w.git("rm", "-q", "src/extra")
    w.git("commit", "-qm", "gone")
    (w.top / "words").write_text("")
    has(w.there("empty"), "names none, so nothing was sent")
    (w.top / "words").unlink()
    has(w.there("missing"), "can't be read, so nothing was sent")
    assert len(w.calls()) == before, "a machine was started"


# Point 5: what never counts as a pass.

def not_done(w, name, reason, **more):
    said = w.there(name, **more)
    has(said, f"{name}: NOT DONE, {reason}")
    end = w.log()[-1]
    assert end["result"] == "not done" and reason in end["reason"], end


def test_5_lost(w):
    w.template()
    not_done(w, "lost", "the machine was lost", check="touch ~/gone; kill -9 $PPID")
    assert w.show("lost", "src/a.txt") == "one\nmore", "the work from before the loss is missing"
    not_done(w, "lost-early", "the machine was lost", run="echo '1 passed'; touch ~/gone; kill -9 $PPID")


def test_5_memory(w):
    w.template()
    not_done(w, "memory", "no memory was left during the check", check="echo oom_kill 8 > ~/vmstat; echo 3 passed")
    not_done(w, "killed", "no memory was left during the check", check="echo 3 passed; kill -9 $$")


def test_5_time(w):
    w.template()
    began = time.monotonic()
    not_done(w, "slow-check", "the time was over", minutes=0.03, check="echo 3 passed; sleep 30")
    not_done(w, "slow-worker", "the time was over", minutes=0.03, run="echo more >> src/a.txt; sleep 30 & wait")
    assert time.monotonic() - began < 15
    assert w.show("slow-worker", "src/a.txt") == "one\nmore"


def test_5_no_tests(w):
    w.template()
    not_done(w, "zero", "the check ran 0 tests", check="echo 0 passed")
    not_done(w, "silent", "the check ran 0 tests", check="true")


def test_5_not_loaded(w):
    w.template()
    not_done(w, "no-tool", "the check didn't load, exit 127", check="no-such-tool")
    not_done(w, "no-build", "the check didn't load, exit 2", check="echo 'syntax error'; exit 2")


def test_5_red(w):
    w.template()
    not_done(w, "red", "the check failed, exit 1", check="echo 2 passed, 1 failed; exit 1")
    not_done(w, "idle", "the worker changed nothing", run="true")
    not_done(w, "fixer", "the check itself changed files", check="echo x >> src/b.txt; echo 1 passed")


# Point 6: what comes back.

def test_6_comes_back(w):
    w.template()
    run = ("echo first >> src/a.txt; git add -A; git commit -qm 'first step'; "
           "echo mine > src/b.txt; echo other > src/other.txt; rm src/words.txt; ln -s /etc/passwd src/link; echo last >> src/a.txt")
    for place in ("cloud", "here"):
        name = f"reach-{place}"
        said = w.tool("run", w.slice(name, files=["src/a.txt", "src/link"], run=run), "--place", place, expect=1)
        has(said, "NOT DONE, it changed files that aren't its own: src/b.txt, src/link, src/other.txt, src/words.txt")
        assert w.changed(name) == ["src/a.txt"] and w.show(name, "src/a.txt") == "one\nfirst\nlast"
        subjects = w.git("log", "--format=%s", f"main..slice/{name}").splitlines()
        assert subjects[0].startswith(f"slice {name}: unfinished, it changed files") and subjects[-1] == "first step", subjects
        assert NAME in w.git("log", "-1", "--format=%an", f"slice/{name}")
        patch = next(w.state.glob(f"*/runs/{name}/refused.patch")).read_text()
        has(patch, "+other", f"-By {NAME}")


def test_6_ownership(w):
    run = "rm src/a.txt; mkdir src/a.txt; echo in > src/a.txt/new; chmod +x src/b.txt; git checkout -q --orphan else; git add -A; git commit -qm all"
    w.template()
    for place in ("cloud", "here"):
        has(w.tool("run", w.slice(f"own-{place}", files=["src/a.txt/**", "src/b.txt", "src/a.txt"], run=run), "--place", place), "done")
        assert w.changed(f"own-{place}") == ["src/a.txt", "src/a.txt/new", "src/b.txt"]
        has(w.git("ls-tree", f"slice/own-{place}", "src/b.txt"), "100755")


# Point 7: the log and the limits.

def test_7_log_and_limits(w):
    w.template()
    has(w.there("priced"), "done")
    start, end = w.log()[-2:]
    assert (start["event"], start["slice"], start["place"]) == ("start", "priced", "cloud") and start["time"]
    assert (end["event"], end["result"]) == ("end", "done") and end["dollars"] >= 0 and "minutes" in end and end["head"]
    w.settings["limits"]["dollars_a_month"] = 0.01
    w.save()
    has(w.there("dear"), "no free place. cloud: the month could cost")
    w.settings["limits"] = {"at_once": 1}
    w.save()
    slow = w.start("run", w.slice("slow", run="sleep 20"))
    wait_for(lambda: w.log()[-1]["slice"] == "slow")
    has(w.tool("run", w.slice("late"), expect=3), "1 slices run already, the limit is 1")
    has(w.tool("status", expect=0), "runs: slow on here", "ended: priced: done", "this month: $")
    slow.send_signal(signal.SIGTERM)
    has(slow.communicate(timeout=20)[0], "slow: NOT DONE, it was stopped by hand")


# Point 8: machines go away.

def only_template(w):
    left = w.machines()
    assert len(left) == 1, f"{len(left)} machines are left, not only the template"


def test_8_deleted(w):
    (w.cloud / "someone-elses").mkdir()
    w.template()
    has(w.there("fine"), "fine: done")
    has(w.there("failed", run="exit 3"), "failed: NOT DONE, the worker ended with 3")
    (w.cloud / "unreachable").touch()
    has(w.there("deaf"), "deaf: NOT DONE, the machine doesn't answer")
    (w.cloud / "unreachable").unlink()
    (w.cloud / "someone-elses").rmdir()
    only_template(w)
    assert all(600 < int(c.split()[2]) <= 60 * 91 for c in w.calls() if c.startswith("create")), w.calls()


def test_8_ctrl_c(w):
    w.template()
    process = w.start("run", w.slice("cut", run="echo half >> src/a.txt; sleep 30"), "--place", "cloud", FAKE_SLOW="0.5")
    wait_for(lambda: any("half" in path.read_text() for path in w.cloud.glob("*/slice/tree/src/a.txt")))
    process.send_signal(signal.SIGINT)
    wait_for(lambda: w.calls()[-1].startswith("delete"))
    process.send_signal(signal.SIGINT)
    has(process.communicate(timeout=20)[0], "cut: NOT DONE, it was stopped by hand")
    assert w.show("cut", "src/a.txt") == "one\nhalf"
    only_template(w)
    # While the provider is still starting the machine, its id isn't known yet
    process = w.start("run", w.slice("early"), "--place", "cloud", FAKE_SLOW="1")
    wait_for(lambda: len(w.machines()) == 2)
    process.send_signal(signal.SIGINT)
    has(process.communicate(timeout=20)[0], "early: NOT DONE, it was stopped by hand")
    only_template(w)


def test_8_cut_off(w):
    (w.cloud / "someone-elses").mkdir()
    w.template()
    process = w.start("run", w.slice("dead", run="sleep 5"), "--place", "cloud")
    wait_for(lambda: any(w.state.glob("*/machines/*.json")))
    process.kill()
    process.communicate()
    assert len(w.machines()) == 3
    w.tool("clean", expect=0)
    has(w.tool("status"), "ended: dead: not done, its run was cut off")
    (w.cloud / "no-delete").touch()
    has(w.there("stuck"), "is NOT deleted, run `clean`", "stuck: done")
    (w.cloud / "no-delete").unlink()
    w.tool("clean", expect=0)
    has(w.tool("join", "stuck", expect=0), "joined: stuck")
    assert (w.cloud / "someone-elses").exists(), "a machine was deleted that the tool didn't make"
    (w.cloud / "someone-elses").rmdir()
    only_template(w)


# Joining, the queue, the relay, templates and the provider's adapter.

def test_9_join(w):
    first, second = w.slice("first"), w.slice("second", files=["src/b.txt"], run="echo b >> src/b.txt")
    w.tool("run", first, second, expect=0)
    w.tool("run", w.slice("clash", run="echo different >> src/a.txt"), expect=0)
    w.tool("run", w.slice("red", files=["src/c.txt"], run="echo BROKEN > src/c.txt"), expect=1)
    w.tool("run", w.slice("touched", files=["src/d.txt"], run="echo d > src/d.txt"), expect=0)
    w.git("update-ref", "refs/heads/slice/touched", "main")
    w.git("checkout", "-qb", "together")
    said = w.tool("join", "first", "red", "touched", "never", "second", "clash", "last", expect=1)
    has(said, "joined: first, second\n", "left out: red: not done, the check failed", "left out: touched: its branch was changed after its check",
        "left out: never: it never ran", "left out: last: not tried", "STOPPED: clash conflicts with first in src/a.txt")
    assert w.git("status", "--porcelain") == ""
    assert w.git("log", "--first-parent", "--reverse", "--format=%s", "main..").splitlines() == ["Join slice first", "Join slice second"]
    said = w.tool("clean", "red", expect=0)
    has(said, "deleted: slice/first", "deleted: slice/second", "deleted: slice/red", "kept: clash isn't in this branch")


def test_9_queue(w):
    w.template()
    for place in w.settings["places"]:
        place["at_once"] = 1
    w.settings["check"] = "echo 1 passed"
    w.save()
    slices = [w.slice(f"q{i}", files=[f"src/q{i}.txt"], run=f"echo {i} > src/q{i}.txt; sleep 0.3") for i in range(5)]
    said = w.tool("run", *slices, "--at-once", "2", expect=0)
    has(said, "5 of 5 slices are done. Next: join q0 q1 q2 q3 q4")
    now, most = 0, 0
    for row in w.log():
        if row["slice"].startswith("q"):
            now += 1 if row["event"] == "start" else -1
            most = max(most, now)
    assert most == 2, f"{most} at once"
    process = w.start("run", *(w.slice(f"s{i}", files=[f"src/s{i}"], run=f"echo > src/s{i}; sleep 30") for i in range(3)))
    wait_for(lambda: sum(row["event"] == "start" and row["slice"][0] == "s" for row in w.log()) == 2 and len(w.machines()) == 2)
    process.send_signal(signal.SIGINT)
    said = process.communicate(timeout=30)[0]
    has(said, "0 of 3 slices are done", "never started: s")
    assert said.count("NOT DONE, it was stopped by hand") == 2, said
    only_template(w)
    w.tool("template", "delete", "cloud", expect=0)
    w.settings["places"].pop(0)
    w.save()
    has(w.tool("run", w.slice("n1"), w.slice("n2", files=["src/n"]), expect=1), "has no template yet", "never started: n1, n2")


class Model(http.server.BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Model.seen.append((self.path, self.headers.get("Authorization"), body))
        self.send_response(200)
        self.end_headers()
        if b"silent" in body:
            return self.wfile.write(b"{}")
        self.wfile.write(b'data: {"message": {"usage": {"input_tokens": 1000, "output_tokens": 1}}}\n\n'
                         b'data: {"usage": {"output_tokens": 2000}}\n\ndata: [DONE]\n')


def test_9_relay(w):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Model.seen = []
    ask = ("curl -s -o /dev/null -w '%{http_code} ' -H \"Authorization: Bearer $SLICE_API_KEY\" -d '{\"a\": \"$WHAT\"}' \"$SLICE_API_URL\"")
    w.settings["workers"]["agent"] = {
        "command": f"env > {w.top}/env; for path in /v1/chat /v1/keys /v1/chat /v1/chat; do {ask}$path; done > src/a.txt; "
                   "curl -s -o /dev/null -w '%{http_code}' -d '{}' $SLICE_API_URL/v1/chat >> src/a.txt", "rounds": 1, "dollars": 0.05,
        "relay": {"upstream": f"http://127.0.0.1:{server.server_address[1]}", "paths": ["/v1/chat"], "key_env": "MODEL_KEY",
                  "prices": {"input_tokens": 5, "output_tokens": 10}}}
    w.save()
    w.template()
    has(w.there("model", run=None, brief="Ask."), "model: done")
    assert w.show("model", "src/a.txt") == "200 403 200 402 401", w.show("model", "src/a.txt")
    assert [(path, key) for path, key, _ in Model.seen] == [("/v1/chat", "Bearer model-key-123")] * 2
    assert abs(w.log()[-1]["dollars"] - 0.05) < 0.002, w.log()[-1]
    assert "model-key-123" not in (w.top / "env").read_text()
    agent = w.settings["workers"]["agent"]
    agent["command"] = "WHAT=silent; for i in 1 2; do " + ask.replace("$WHAT", "silent") + "/v1/chat; done > src/a.txt"
    w.save()
    has(w.there("blind", run=None, brief="Ask."), "or more")
    assert w.show("blind", "src/a.txt") == "200 402"
    server.shutdown()


def test_9_template(w):
    w.template()
    has(w.there("warm", check="test -f ~/warm && echo 1 passed"), "warm: done")
    old = w.machines()[0].name
    w.template()
    assert f"delete {old}" in w.calls() and w.machines()[0].name != old
    w.settings["places"][1]["setup"] = "exit 4"
    w.save()
    has(w.tool("template", "make", "cloud", expect=1), "NOT DONE, setup ended with 4")
    (w.cloud / "odd-answer").touch()
    has(w.tool("template", "make", "cloud"), "NOT DONE, slice-workers failed: KeyError('hostKey')")
    has(w.there("odd"), "odd: NOT DONE, slice-workers failed: KeyError('hostKey')")
    (w.cloud / "odd-answer").unlink()
    only_template(w)
    w.tool("template", "delete", "cloud", expect=0)
    assert not w.machines()


def test_9_boat(w):
    """The adapter for boat.dev against a stand-in for its API."""
    seen, answers = [], []

    class Api(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.command, self.path, dict(self.headers), json.loads(body) if body else None))
            status, answer = answers.pop(0)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(answer).encode())

        do_GET = do_DELETE = do_POST

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    boat = providers.Boat("k", w.top / "boat")
    boat.API = f"http://127.0.0.1:{server.server_address[1]}"
    answers[:] = [(503, {"error": {"code": "busy", "retryAfterSeconds": 0.01}}), (202, {"sandbox": {"id": "bx_1"}})]
    assert boat.create(600, {"type": "large"}, "bx_0") == "bx_1"
    assert seen[0][1] == "/sandboxes/bx_0/fork" and seen[0][3] == {"type": "large", "noEnv": True, "monitoring": False, "ttlSeconds": 600}
    assert seen[0][2]["Idempotency-Key"] == seen[1][2]["Idempotency-Key"]
    answers[:] = [(429, {"error": {"code": "limit_reached", "message": "no more"}})]
    try:
        boat.create(600, {})
        raise AssertionError("a limit isn't a reason to try again")
    except providers.Refused as no:
        has(str(no), "limit_reached")
    answers[:] = [(202, {}), (404, {})]
    boat.delete("bx_1")
    boat.delete("bx_1")
    assert seen[-1][0] == "DELETE" and seen[-1][2]["X-Ascii-Confirm-Delete"] == "bx_1"
    boat.rows["bx_1"] = ["ssh", "user@host"]
    line = boat.command("bx_1", "echo 'a b'", 99)
    assert line[:5] == ["ssh", "-o", "ExitOnForwardFailure=yes", "-R", "127.0.0.1:99:127.0.0.1:99"]
    assert subprocess.run(["bash", "-c", line[-1]], capture_output=True, text=True).stdout == "a b\n"
    server.shutdown()


TESTS = {name[5:]: one for name, one in list(globals().items()) if name.startswith("test_")}

# (point, what is taken out, old text, new text, the test that has to fail)
BREAKS = [
    (4, "send.paths isn't asked", 'return matches(path, send["paths"]) and', "return", "4_sent"),
    (4, "the words aren't replaced, and the second look stops it", "return dress(row[0], hit[0]) if row else hit[0]", "return hit[0]", "4_sent"),
    (4, "the words aren't put back", "        return self.back(text)\n", "        return text\n", "4_sent"),
    (4, "no second look", "        if self.words.left_in(data):", "        if False:", "4_second_look"),
    (4, "no look for keys", "        if any(key in data for key in self.keys):", "        if False:", "4_second_look"),
    (4, "a source without words is fine", "        if not found:\n            raise Stop(", "        if False:\n            raise Stop(", "4_second_look"),
    (5, "a lost machine isn't noticed", "            raise Lost(self.lost_reason)", "            return 0, 0, said", "5_lost"),
    (5, "no look at the count of processes ended for memory", "if ended > 0 or code == 137:", "if False:", "5_memory"),
    (5, "time over isn't a failure", "        if late:\n", "        if False:\n", "5_time"),
    (5, "zero tests are enough", 'if ran < max(tests.get("min", 1), 1):', "if False:", "5_no_tests"),
    (5, "a check that didn't load isn't told apart", "if code in (126, 127) or code and not ran:", "if False:", "5_not_loaded"),
    (5, "the check's exit code isn't looked at", "            if code:\n                return f\"the check failed", "            if False:\n                return f\"the check failed", "5_red"),
    (6, "every file may come back", 'return mode in ("000000", "100644", "100755") and matches(path, self.slice.files)', "return True", "6_comes_back"),
    (6, "links may come back", 'return mode in ("000000", "100644", "100755") and', "return", "6_comes_back"),
    (6, "refused files aren't a failure", "if refused else\n", "if False else\n", "6_comes_back"),
    (6, "unfinished work isn't marked", "    if reason and job.head != job.base:", "    if False:", "6_comes_back"),
    (8, "the machine isn't deleted at the end", "            self.provider.delete(self.machine)\n", "            pass\n", "8_deleted"),
    (8, "Ctrl-C during the start forgets the machine", "        with Hold():                             # a machine", "        if True:                             # a machine", "8_ctrl_c"),
    (8, "a second Ctrl-C stops the cleanup", "            with Hold():\n                finish(", "            if True:\n                finish(", "8_ctrl_c"),
    (8, "machines of runs that were cut off stay", "                        self.provider(row).delete(row[\"id\"])\n", "                        pass\n", "8_cut_off"),
    (8, "the provider gets no useful time limit", "self.provider.create(seconds,", "self.provider.create(10**6,", "8_deleted"),
]


def run_test(name):
    with tempfile.TemporaryDirectory(prefix="slice-test-", ignore_cleanup_errors=True) as folder:
        began = time.monotonic()
        try:
            TESTS[name](World(Path(folder).resolve()))
            return name, None, time.monotonic() - began
        except Exception as error:
            return name, f"{type(error).__name__}: {error}", time.monotonic() - began


def run_break(row):
    point, what, old, new, test = row
    with tempfile.TemporaryDirectory(prefix="slice-break-") as folder:
        plugin = Path(folder) / "plugin"
        for part in ("tools/slice-workers", "hooks/harness-common", "constants/schemas", ".claude-plugin"):
            shutil.copytree(tool.PLUGIN / part, plugin / part, ignore=shutil.ignore_patterns("__pycache__"))
        path = plugin / "tools/slice-workers/slice_workers.py"
        text = path.read_text()
        if text.count(old) != 1:
            return point, what, test, None, f"its text is there {text.count(old)} times"
        path.write_text(text.replace(old, new))
        done = subprocess.run([sys.executable, str(path.parent / "self_test.py"), test], capture_output=True, text=True)
        line = next((line for line in done.stdout.splitlines() if line.startswith("[FAIL]")), done.stderr.strip()[-300:])
        return point, what, test, done.returncode == 1, line


def main():
    if sys.argv[1:2] == ["--as-tool"]:
        providers.PROVIDERS["fake"] = Fake
        tool.VMSTAT, tool.PATIENCE = "$HOME/vmstat", 2
        tool.SELF = [sys.executable, str(HERE / "self_test.py"), "--as-tool"]
        return tool.main(sys.argv[2:])
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        if sys.argv[1:] == ["--breaks"]:
            good = 0
            for point, what, test, red, line in pool.map(run_break, BREAKS):
                good += bool(red)
                print(f"[{'RED' if red else 'NOT NOTICED'}] point {point}, {what}\n      {line[:260]}", flush=True)
            print(f"{good} of {len(BREAKS)} breaks noticed")
            return 0 if good == len(BREAKS) else 1
        names = [name for name in TESTS if not sys.argv[1:] or any(part in name for part in sys.argv[1:])]
        failed = 0
        for name, fault, seconds in pool.map(run_test, names):
            failed += bool(fault)
            print(f"[{'FAIL' if fault else 'PASS'}] {name} ({seconds:.1f} s){': ' + ' '.join(fault.split())[:900] if fault else ''}", flush=True)
    print(f"{len(names) - failed} passed, {failed} failed")
    return 1 if failed or not names else 0


if __name__ == "__main__":
    sys.exit(main())
