#!/usr/bin/env python3
"""Gives one small slice of work to one short-lived worker, which checks its own work and brings it back.

  slice_workers.py run SLICE.json ...    does these slices, as many at once as the settings allow
      --base REF     the commit they start from (HEAD)
      --place NAME   only this place
      --at-once N    fewer at once than the settings allow
  slice_workers.py join NAME ...         merges the slices that passed into the current branch, in this order
  slice_workers.py template make|delete PLACE    the machine that the place's machines are copies of
  slice_workers.py status                what runs, what ended, which machines there are, what the month cost
  slice_workers.py clean [NAME ...]      deletes what runs that were cut off left, and branches that were joined.
                                         A named slice goes even when it wasn't joined

The settings are `slice_workers` in .process/harness.json. README.md beside this file explains them.
Exit codes: 0 done, 1 not done, 2 refused before anything started, 3 no free place.
"""
import argparse
import contextlib
import fcntl
import hashlib
import hmac
import http.server
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent.parent
sys.path[:0] = [str(HERE), str(PLUGIN / "hooks" / "harness-common")]
import harness_common as common  # noqa: E402
import providers  # noqa: E402

SCHEMAS = PLUGIN / "constants" / "schemas"
VMSTAT = "/proc/vmstat"          # where Linux counts the processes it ended because memory was full
PATIENCE = 300                   # seconds a queue waits for a place while none of its own slices runs
OVERHEAD = 30                    # minutes a machine may live beyond the slice's own limit, to start and to bring work back
NEVER = [".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", ".netrc", ".npmrc", ".pypirc"]
SELF = [sys.executable, str(HERE / "slice_workers.py")]     # how a queue starts the run of one slice
AS_THE_TOOL = ["-c", "user.name=slice", "-c", "user.email=slice@localhost", "-c", "commit.gpgsign=false",
               "-c", "core.hooksPath=/dev/null"]


class Stop(Exception):
    """Nothing was started or sent: exit 2."""


class NoPlace(Exception):
    """No place is free: exit 3."""


class NotDone(Exception):
    """Why a slice isn't done."""


class Lost(NotDone):
    """The machine is gone, so nothing more can be asked of it."""


def say(text):
    print(text, flush=True)


# Ctrl-C and a stop from outside end a run in an orderly way, except while a machine is being started or deleted.

class Hold:
    depth, waiting = 0, False

    def __enter__(self):
        Hold.depth += 1

    def __exit__(self, *_):
        Hold.depth -= 1
        if Hold.waiting and not Hold.depth:
            Hold.waiting = False
            raise KeyboardInterrupt


def on_signal(*_):
    if Hold.depth:
        Hold.waiting = True
    else:
        raise KeyboardInterrupt


# Git, and the settings.

def clean_env(without=()):
    """This process's environment without Git's own variables and without the named keys."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k not in without}


def git(folder, *arguments, given=None, env=None, raw=False, ok=(0,)):
    done = subprocess.run(["git", "-C", str(folder), *arguments], input=given, capture_output=True,
                          env={**clean_env(), **(env or {})}, **({} if given is not None else {"stdin": subprocess.DEVNULL}))
    if done.returncode not in ok:
        raise NotDone(f"git {arguments[0]}: {done.stderr.decode(errors='replace').strip()[-300:]}")
    return done.stdout if raw else done.stdout.decode(errors="surrogateescape").strip()


def validate(value, schema, where, top):
    """The part of JSON Schema that the two schema files use. Returns the first fault, or None."""
    if "$ref" in schema:
        schema = top["$defs"][schema["$ref"].rsplit("/", 1)[1]]
    kinds = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}
    kind = schema.get("type")
    if kind and (not isinstance(value, kinds[kind]) or isinstance(value, bool) and kind != "boolean"):
        return f"{where} has to be of type {kind}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{where} has to be one of {', '.join(map(str, schema['enum']))}"
    if kind in ("integer", "number"):
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            return f"{where} is {value}, outside {schema.get('minimum', '')} to {schema.get('maximum', '')}"
    if kind == "string":
        if len(value) < schema.get("minLength", 0) or not re.search(schema.get("pattern", ""), value):
            return f"{where} isn't usable: {value!r}"
    if kind == "array":
        if len(value) < schema.get("minItems", 0):
            return f"{where} is empty"
        for i, one in enumerate(value):
            fault = validate(one, schema.get("items", {}), f"{where}[{i}]", top)
            if fault:
                return fault
    if kind == "object":
        known = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                return f"{where} has no {name}"
        for name, one in value.items():
            rule = known.get(name, schema.get("additionalProperties", True))
            if rule is False:
                return f"{where} has an unknown entry {name}"
            fault = validate(one, rule, f"{where}.{name}", top) if isinstance(rule, dict) else None
            if fault:
                return fault
    return None


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        raise Stop(f"{path}: {error}") from None


def load_settings(root):
    settings = (common.load_harness(root) or {}).get("slice_workers")
    if settings is None:
        raise Stop("no slice_workers in .process/harness.json")
    top = read_json(SCHEMAS / "harness.schema.json")
    fault = validate(settings, top["properties"]["slice_workers"], "slice_workers", top)
    if fault:
        raise Stop(fault)
    names = [place["name"] for place in settings["places"]]
    if len(set(names)) < len(names):
        raise Stop("two places have the same name")
    for place in settings["places"]:
        if place["kind"] == "local":
            continue
        if place["kind"] not in providers.PROVIDERS:
            raise Stop(f"place {place['name']}: no provider {place['kind']}, only local, {', '.join(providers.PROVIDERS)}")
        missing = [name for name in ("key_env", "dollars_an_hour") if name not in place]
        if missing or "send" not in settings:
            raise Stop(f"place {place['name']} is rented and needs {' and '.join(missing) or 'the setting send'}")
    for name, worker in settings.get("workers", {}).items():
        if "relay" in worker and "dollars" not in worker and "dollars_a_month" in settings["limits"]:
            raise Stop(f"worker {name} needs a limit in dollars, because the month has one")
    return settings


def key_names(settings):
    return [x["key_env"] for x in [*settings["places"], *(w.get("relay", {}) for w in settings.get("workers", {}).values())]
            if "key_env" in x]


def key_of(name):
    key = os.environ.get(name, "")
    if not key:
        raise Stop(f"{name} isn't set")
    return key


def matches(path, globs):
    """Whether a pattern takes this path. `*` stays in one folder and `**` doesn't."""
    return any(common._glob_regex(pattern).match(path) for pattern in globs)


class Slice:
    def __init__(self, path, settings):
        self.path = str(path)
        row = read_json(path)
        schema = read_json(SCHEMAS / "slice.schema.json")
        fault = validate(row, schema, str(path), schema)
        if fault:
            raise Stop(fault)
        self.name, self.files, self.minutes = row["name"], row["files"], row["minutes"]
        if "brief" in row and "brief_file" in row or "run" in row and "worker" in row:
            raise Stop(f"{path}: brief or brief_file, and run or worker, not both")
        self.brief = row.get("brief", "")
        if "brief_file" in row:
            try:
                self.brief = (Path(path).parent / row["brief_file"]).read_text()
            except OSError as error:
                raise Stop(f"{path}: {error}") from None
        self.checks = [check for check in (settings.get("check"), row.get("check")) if check]
        if not self.checks:
            raise Stop(f"{path}: no check, neither here nor in the settings")
        workers = settings.get("workers", {})
        self.worker = None                       # an agent's settings, a plain command, or nothing but the check
        if "run" in row:
            self.worker = {"command": row["run"], "rounds": 1, "plain": True}
        elif self.files:
            name = row.get("worker") or (next(iter(workers)) if len(workers) == 1 else None)
            if name not in workers:
                raise Stop(f"{path}: no worker {name!r} in the settings" if name else f"{path}: needs run or worker")
            if not self.brief.strip():
                raise Stop(f"{path}: an agent needs a brief")
            self.worker = workers[name]
        self.branch = f"slice/{self.name}"

    def dollars(self):
        return (self.worker or {}).get("dollars", 0.0) if "relay" in (self.worker or {}) else 0.0


# Words that must not leave.

def dress(new, like):
    """`new` with the capitals of `like`, letter by letter."""
    return "".join(n.upper() if l.isupper() else n for n, l in zip(new, like))


class Words:
    """Puts a made-up word of the same length and capitals in the place of each word that must not leave, and back."""

    def __init__(self, words, salt, text):
        """`words` is {word: whole}. With whole, the word counts only when it stands alone."""
        everything = text.lower()
        rows = {}
        for word, whole in sorted({w.lower(): x for w, x in words.items()}.items(), key=lambda row: (-len(row[0]), row[0])):
            if len(word) < 3 or not any(c.isalnum() for c in word):
                raise Stop("a word that must not leave is shorter than three letters, so it can't be replaced safely")
            if word in rows:
                continue
            for count in range(10000):
                stream = hmac.new(salt, f"{count} {word}".encode(), hashlib.sha256).digest()
                while len(stream) < len(word):
                    stream += hashlib.sha256(stream).digest()
                made = "".join(chr(97 + b % 26) if c.isalpha() else chr(48 + b % 10) if c.isdigit() else c for c, b in zip(word, stream))
                taken = [*rows, *(m for m, _ in rows.values()), *map(str.lower, words)]
                if made not in everything and not any(made in t or t in made for t in taken):
                    break
            else:
                raise Stop("no made-up word found that doesn't occur already")
            rows[word] = (made, whole)
            parts, made_parts = re.split(r"(\W+)", word), re.split(r"(\W+)", made)
            if len(parts) > 1 and "@" not in word and "." not in word:    # "Jane Roe" is also jane_roe, jane-roe and JaneRoe
                for between in ("", "_", "-", "."):
                    rows.setdefault(between.join(parts[::2]), (between.join(made_parts[::2]), whole))
        self.rows = rows
        self.there = self.replacer({w: (m, x) for w, (m, x) in rows.items()})
        self.back = self.replacer({m: (w, x) for w, (m, x) in rows.items()})

    @staticmethod
    def replacer(table):
        if not table:
            return lambda text: text
        edge = {True: (r"(?<![^\W_])", r"(?![^\W_])"), False: ("", "")}
        find = re.compile("|".join(edge[table[w][1]][0] + re.escape(w) + edge[table[w][1]][1] for w in sorted(table, key=len, reverse=True)), re.I)

        def one(hit):
            row = table.get(hit[0].lower())
            return dress(row[0], hit[0]) if row else hit[0]
        return lambda text: find.sub(one, text)

    def hide(self, text):
        made = self.there(text)
        if self.back(made) != text:
            raise Stop("a text can't be changed back after its words were replaced, so nothing was sent")
        return made

    def show(self, text):
        return self.back(text)

    def left_in(self, data):
        """Whether one of the words is still in these bytes. It doesn't use the replacing code."""
        text = data.decode("utf-8", "replace").lower()
        wide = [data.decode(code, "replace").lower() for code in ("utf-16-le", "utf-16-be")] if b"\0" in data else []
        for word, (_, whole) in self.rows.items():
            for one in (text, *wide):
                at = one.find(word)
                while at >= 0:
                    sides = one[max(at - 1, 0):at] + one[at + len(word):at + len(word) + 1]
                    if not whole or not any(c.isalnum() for c in sides):
                        return True
                    at = one.find(word, at + 1)
        return False


def secret_words(root, settings):
    words = {}
    for source in settings["send"].get("words", []):
        whole = source.get("whole_word", False)
        if source.get("git_identity"):
            found = [git(root, "config", name, ok=(0, 1)) for name in ("user.name", "user.email")]
        elif "file" in source:
            path = Path(source["file"]).expanduser()
            try:
                text = (path if path.is_absolute() else root / path).read_text()
            except OSError:
                raise Stop("a file with words that must not leave can't be read, so nothing was sent") from None
            found = re.findall(source["pattern"], text, re.M) if "pattern" in source else text.splitlines()
            found = [hit if isinstance(hit, str) else next(filter(None, hit), "") for hit in found]
        else:
            raise Stop("an entry of send.words names neither git_identity nor a file")
        found = [word.strip() for word in found if word.strip()]
        if not found:
            raise Stop("a source of words that must not leave names none, so nothing was sent")
        for word in found:
            words[word] = whole and words.get(word, True)
    return words


# What is sent.

def tree_of(folder, commit):
    """[(mode, blob, path)] of a commit."""
    rows = git(folder, "ls-tree", "-r", "-z", commit, raw=True).split(b"\0")
    return [(r.split()[0].decode(), r.split()[2].decode(), r.split(b"\t", 1)[1].decode(errors="surrogateescape")) for r in rows if r]


def blobs(folder, shas):
    """The contents of these blobs, in order."""
    data, at, out = git(folder, "cat-file", "--batch", given="".join(s + "\n" for s in shas).encode(), raw=True), 0, []
    for _ in shas:
        end = data.index(b"\n", at)
        size = int(data[at:end].split()[2])
        out.append(data[end + 1:end + 1 + size])
        at = end + size + 2
    return out


def may_leave(path, settings):
    send = settings["send"]
    never = [*NEVER, *send.get("never", [])]
    return matches(path, send["paths"]) and not matches(path, never) and not matches(path.rsplit("/", 1)[-1], [n for n in never if "/" not in n])


def quoted(path):
    return b'"' + path.encode(errors="surrogateescape").replace(b"\\", b"\\\\").replace(b'"', b'\\"').replace(b"\n", b"\\n") + b'"'


class Parcel:
    """A bare repository with one commit: the allowed files of the base, with the words replaced."""

    def __init__(self, root, settings, base, folder, salt):
        self.git = folder
        rows = [row for row in tree_of(root, base) if row[0] != "160000" and may_leave(row[2], settings)]
        if not rows:
            raise Stop("send.paths allows none of the files, so there is nothing to send")
        data = blobs(root, [sha for _, sha, _ in rows])
        texts = []
        for one in data:
            try:
                texts.append(one.decode("utf-8"))
            except UnicodeDecodeError:
                texts.append(None)
        words = secret_words(root, settings)
        self.words = Words(words, salt, "\n".join([*(t for t in texts if t is not None), *(p for _, _, p in rows)]))
        self.keys = [os.environ[name].encode() for name in key_names(settings) if os.environ.get(name)]
        shutil.rmtree(folder, ignore_errors=True)
        subprocess.run(["git", "init", "-q", "--bare", str(folder)], check=True, env=clean_env(), capture_output=True)
        stream = [b"commit refs/heads/base\ncommitter slice <slice@localhost> 0 +0000\ndata 4\nbase\n"]
        for (mode, _, path), one, text in zip(rows, data, texts):
            body = one if text is None else self.words.hide(text).encode()
            stream.append(b"M %s inline %s\ndata %d\n%s\n" % (mode.encode(), quoted(self.words.hide(path)), len(body), body))
        git(folder, "fast-import", "--quiet", given=b"".join(stream))
        self.base = git(folder, "rev-parse", "refs/heads/base")
        sent = tree_of(folder, self.base)
        for (_, _, path), one in zip(sent, blobs(folder, [sha for _, sha, _ in sent])):
            self.look(path.encode(errors="surrogateescape"), "a file's name")
            self.look(one, self.words.show(path))

    def look(self, data, where):
        """The second look, at what is really about to be sent."""
        if self.words.left_in(data):
            raise Stop(f"a word that must not leave is still in {where}, so nothing was sent")
        if any(key in data for key in self.keys):
            raise Stop(f"a key is in {where}, so nothing was sent")

    def text(self, text, where="a command or brief"):
        made = self.words.hide(text)
        self.look(made.encode(errors="surrogateescape"), where)
        return made


# Places: this machine, or a rented one. Both hold the slice's tree on a detached commit, and a worker changes it there.

class Place:
    """What both kinds of place do in the same way."""
    lost_reason = "the command was ended from outside"

    def __init__(self, row, job):
        self.row, self.job, self.tree, self.home = row, job, None, None
        self.profile = ""

    def utility(self, script, given=None, seconds=600):
        """Runs one of the tool's own small scripts there and returns what it said."""
        try:
            done = subprocess.run(self.line(script), capture_output=True, timeout=seconds, env=self.job.env(),
                                  **({"input": given} if given is not None else {"stdin": subprocess.DEVNULL}))
        except subprocess.TimeoutExpired:
            raise Lost("the machine was lost: it doesn't answer") from None
        if done.returncode:
            raise Lost(f"the machine was lost or can't do its part: {done.stderr.decode(errors='replace').strip()[-200:]}")
        return done.stdout

    def put(self, name, text):
        self.utility(f"mkdir -p {self.home} && cat > {self.home}/{name}", self.out(text).encode(errors="surrogateescape"))

    def random(self, size):
        """Random characters that the replacing of words leaves as they are."""
        while True:
            made = secrets.token_hex(size)
            if self.out(made) == made:
                return made

    def execute(self, command, env, log, deadline, port=None):
        """Runs a command in the tree until the deadline. Returns (exit code, processes ended for memory, output)."""
        nonce = self.random(8)
        names = "".join(f"export {name}={value}\n" for name, value in env.items())
        prefix = " ".join(map(shlex.quote, self.row.get("prefix", [])))
        script = f"""{self.profile}cd {self.tree} || exit 97
{names}ended() {{ n=$(awk '$1=="oom_kill"{{print $2}}' {VMSTAT} 2>/dev/null); echo "${{n:-0}}"; }}
before=$(ended); set -m
{prefix} bash -c {shlex.quote(command)} </dev/null &
pid=$!; echo $pid > {self.home}/pid; wait $pid; code=$?
kill -KILL -- -$pid 2>/dev/null
echo; echo "{nonce} $code $(( $(ended) - before ))"
"""
        with open(log, "wb") as out:
            process = subprocess.Popen(self.line(self.out(script), port), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                       env=self.job.env(), start_new_session=True)
            try:
                process.wait(timeout=max(deadline - time.monotonic(), 0))
                late = False
            except subprocess.TimeoutExpired:
                late = True
            finally:
                if process.poll() is None:
                    with contextlib.suppress(NotDone):
                        self.utility(f'kill -KILL -- "-$(cat {self.home}/pid)" 2>/dev/null; true', seconds=30)
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
        said = self.back(Path(log).read_bytes().decode(errors="replace"))
        end = re.search(rf"\n{nonce} (\d+) (-?\d+)\s*$", said)
        said = said[:end.start()] if end else said
        Path(log).write_text(said, errors="replace")
        if late:
            raise NotDone(f"the time was over, {self.job.slice.minutes:g} minutes")
        if not end:
            raise Lost(self.lost_reason)
        return int(end[1]), int(end[2]), said

    def commit(self, message):
        """A script that commits what is in the tree."""
        as_tool = " ".join(AS_THE_TOOL)
        return f"cd {self.tree} && git add -A && {{ git diff --cached --quiet || git {as_tool} commit -qm {shlex.quote(self.out(message))}; }}"


def remove_worktree(root, folder):
    """Twice --force takes a locked one too."""
    git(root, "worktree", "remove", "--force", "--force", str(folder), ok=(0, 128, 255))
    shutil.rmtree(folder, ignore_errors=True)


class Here(Place):
    rented, machine = False, None

    def refuses(self):
        free, need = free_memory(), self.row.get("memory_gb", 0) + self.row.get("leave_free_gb", 0)
        if need and (free is None or free < need):
            return f"needs {need:g} GB of free memory and there are {'an unknown number of' if free is None else round(free, 1)} GB"
        return None

    def prepare(self):
        pass

    def start(self):
        folder = self.job.state.folder / "wt" / self.job.slice.name
        folder.parent.mkdir(exist_ok=True)
        git(self.job.root, "worktree", "add", "-q", "--detach", str(folder), self.job.base)
        self.tree, self.home = shlex.quote(str(folder)), shlex.quote(str(self.job.folder))
        self.folder, self.git, self.base = folder, self.job.root, self.job.base
        if "setup" in self.row:
            code, _, _ = self.execute(self.row["setup"], {}, self.job.folder / "setup.log", time.monotonic() + 60 * self.job.slice.minutes)
            if code:
                raise NotDone(f"the setup of {self.row['name']} ended with {code}")

    def line(self, script, port=None):
        return ["bash", "-c", script]

    def out(self, text):
        return text

    back = out

    def bring(self, message):
        self.utility(self.commit(message))
        return git(self.folder, "rev-parse", "HEAD")

    def stop(self):
        if self.tree:
            remove_worktree(self.job.root, self.folder)


class Rented(Place):
    rented, lost_reason = True, "the machine was lost"

    def __init__(self, row, job):
        super().__init__(row, job)
        self.machine, self.parcel, self.began, self.provider = None, None, None, None
        self.profile = "[ -f ~/.profile ] && . ~/.profile\n"

    def refuses(self):
        if not os.environ.get(self.row["key_env"]):
            return f"{self.row['key_env']} isn't set"
        if not self.template():
            return "has no template yet, make one with `template make`"
        kept = [path for _, _, path in tree_of(self.job.root, self.job.base)
                if matches(path, self.job.slice.files) and not may_leave(path, self.job.settings)]
        return f"{kept[0]} may not be sent" if kept else None

    def template(self):
        path = self.job.state.folder / "templates" / f"{self.row['name']}.json"
        return json.loads(path.read_text())["id"] if path.exists() else None

    def prepare(self):
        self.parcel = Parcel(self.job.root, self.job.settings, self.job.base, self.job.folder / "parcel.git", self.job.state.salt())
        self.git, self.base = self.parcel.git, self.parcel.base
        for text in (self.job.slice.brief, *self.job.slice.checks, (self.job.slice.worker or {}).get("command", "")):
            self.parcel.text(text)

    def start(self, minutes=None, template=True):
        self.provider = self.job.state.provider(self.row)
        seconds = 60 * ((minutes or self.job.slice.minutes) + OVERHEAD)
        with Hold():                             # a machine whose id isn't written down would be forgotten
            self.machine = self.provider.create(seconds, self.row.get("machine", {}), self.template() if template else None)
            self.began = time.time()
            self.job.state.remember(self.machine, self.row, self.job.slice.name, self.began, seconds)
        self.provider.reach(self.machine)
        self.tree, self.home = "~/slice/tree", "~/slice"
        if template:
            self.send()

    def send(self):
        bundle = git(self.parcel.git, "bundle", "create", "-q", "-", "refs/heads/base", raw=True)
        self.utility("set -e; mkdir -p ~/slice/tree; cd ~/slice/tree; git init -q; cat > ../base.bundle\n"
                     "git config user.name slice; git config user.email slice@localhost\n"
                     "git fetch -q ../base.bundle +refs/heads/base:refs/slice/base\n"
                     "git checkout -qf --detach refs/slice/base; git clean -qfd", bundle)

    def line(self, script, port=None):
        return self.provider.command(self.machine, script, port)

    def out(self, text):
        return self.parcel.text(text) if self.parcel else text

    def back(self, text):
        return self.parcel.words.show(text) if self.parcel else text

    def bring(self, message):
        bundle = self.utility(f"{self.commit(message)} && {{ [ \"$(git rev-parse HEAD)\" = {self.base} ] || "
                              f"{{ git update-ref refs/heads/out HEAD && git bundle create -q - refs/heads/out ^{self.base}; }}; }}")
        if not bundle:
            return self.base
        path = self.job.folder / "work.bundle"
        path.write_bytes(bundle)
        git(self.git, "-c", "fetch.fsckObjects=true", "fetch", "-q", "--no-tags", str(path), "+refs/heads/out:refs/slice/out")
        path.unlink()
        return git(self.git, "rev-parse", "refs/slice/out")

    def stop(self):
        if self.machine:
            self.provider.delete(self.machine)
            self.job.state.forget(self.machine)

    def cost(self):
        return (time.time() - self.began) / 3600 * self.row["dollars_an_hour"] if self.began else 0.0


def free_memory():
    """Free memory of this machine in GB, or None."""
    try:
        return int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())[1]) / 2**20
    except (OSError, TypeError):
        pass
    try:
        said = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
        pages = sum(int(n) for n in re.findall(r"Pages (?:free|inactive|speculative):\s+(\d+)", said))
        return pages * int(re.search(r"page size of (\d+)", said)[1]) / 2**30
    except (OSError, TypeError):
        return None


# A model's key stays in this process. A worker gets an address and a password that work only while it runs.

def usage_cost(body, prices):
    """What one answer of a model cost, or None when the answer doesn't tell."""
    most = {}

    def walk(value):
        if isinstance(value, dict):
            for name, one in (value.get("usage") or {}).items() if isinstance(value.get("usage"), dict) else ():
                if isinstance(one, (int, float)) and not isinstance(one, bool):
                    most[name] = max(one, most.get(name, 0))
            value = list(value.values())
        for one in value if isinstance(value, list) else ():
            walk(one)

    text = body.decode(errors="replace")
    for part in [text, *(line[5:] for line in text.splitlines() if line.startswith("data:"))]:
        with contextlib.suppress(ValueError):
            walk(json.loads(part))
    if "cost" in most:
        return float(most["cost"])
    known = [count * prices[name] / 1e6 for name, count in most.items() if name in prices]
    return sum(known) if known else None


class Relay:
    def __init__(self, row, limit, token):
        self.row, self.limit, self.token, self.key = row, limit, token, key_of(row["key_env"])
        self.spent, self.blind, self.lock = 0.0, False, threading.Lock()
        relay = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def no(self, status, why):
                body = json.dumps({"error": {"message": f"slice-workers: {why}"}}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                relay.answer(self)

            do_GET = do_POST

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, ask):
        body = ask.rfile.read(int(ask.headers.get("Content-Length") or 0))
        given = {ask.headers.get("x-api-key"), (ask.headers.get("Authorization") or "").replace("Bearer ", "", 1)}
        if self.token not in given:
            return ask.no(401, "wrong password")
        if ask.path.split("?")[0] not in self.row["paths"]:
            return ask.no(403, "this address isn't in the settings")
        if self.limit is not None and (self.spent >= self.limit or self.blind):
            return ask.no(402, "the cost of an answer is unknown" if self.blind else "the slice's money is used up")
        drop = ("host", "authorization", "x-api-key", "content-length", "accept-encoding", "connection", "cookie")
        headers = {name: value for name, value in ask.headers.items() if name.lower() not in drop}
        name, value = self.row.get("header", "Authorization: Bearer {key}").split(":", 1)
        headers[name] = value.strip().replace("{key}", self.key)
        request = urllib.request.Request(self.row["upstream"].rstrip("/") + ask.path, body if ask.command == "POST" else None, headers, method=ask.command)
        try:
            answer = providers.OPENER.open(request, timeout=900)
        except urllib.error.HTTPError as error:
            answer = error
        except OSError as error:
            return ask.no(502, f"no answer from the model: {type(error).__name__}")
        said, listening, whole = [], True, True
        with answer:
            ask.send_response(answer.status)
            ask.send_header("Content-Type", answer.headers.get("Content-Type", "application/json"))
            ask.end_headers()
            while True:
                try:
                    piece = answer.read1(65536)
                except OSError:
                    whole = False
                    break
                if not piece:
                    break
                said.append(piece)
                with contextlib.suppress(OSError):
                    if listening:
                        listening = False
                        ask.wfile.write(piece)
                        ask.wfile.flush()
                        listening = True
        if answer.status < 300 and ask.command == "POST":
            cost = usage_cost(b"".join(said), self.row.get("prices", {}))
            with self.lock:
                self.spent += cost or 0.0
                self.blind = self.blind or cost is None or not whole

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# What this machine remembers about a repository's slices.

class State:
    def __init__(self, root):
        common_dir = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
        top = Path(os.environ.get("SLICE_WORKERS_STATE") or Path.home() / ".local/state/process-pack/slices")
        self.folder = top / f"{common_dir.parent.name}-{hashlib.sha256(str(common_dir).encode()).hexdigest()[:8]}"
        for name in ("running", "machines", "templates", "runs"):
            (self.folder / name).mkdir(parents=True, exist_ok=True)
        self.folder.chmod(0o700)
        self.root = root

    def salt(self):
        path = self.folder / "salt"
        if not path.exists():
            part = path.with_suffix(f".{os.getpid()}")
            part.write_bytes(secrets.token_bytes(32))
            with contextlib.suppress(FileExistsError):
                os.link(part, path)
            part.unlink()
        return path.read_bytes()

    def provider(self, row):
        return providers.PROVIDERS[row["kind"]](key_of(row["key_env"]), self.folder / "reach")

    def lock(self, name, wait=False):
        """An open file that holds the lock, or None. The lock ends with the process that holds it."""
        held = open(self.folder / "running" / f"{name}.lock", "a")
        try:
            fcntl.flock(held, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            held.close()
            return None
        return held

    def log(self, event, name, **more):
        row = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, "slice": name, **more}
        with open(self.folder / "log.jsonl", "a") as out:
            out.write(json.dumps(row) + "\n")

    def rows(self):
        path = self.folder / "log.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def last_end(self, name):
        return next((row for row in reversed(self.rows()) if row["event"] == "end" and row["slice"] == name), None)

    def spent(self):
        month = time.strftime("%Y-%m")
        return sum(row.get("dollars") or 0 for row in self.rows() if row["event"] != "start" and row["time"].startswith(month))

    def running(self):
        """What is taken now: {slice: {place, most_dollars}}. A run that was cut off counts until its machine is gone."""
        return {path.stem: json.loads(path.read_text()) for path in (self.folder / "running").glob("*.json")}

    def remember(self, machine, row, name, began, seconds):
        write_json(self.folder / "machines" / f"{machine}.json",
                   {"id": machine, "place": row["name"], "kind": row["kind"], "key_env": row["key_env"], "slice": name, "began": began,
                    "most_dollars": seconds / 3600 * row["dollars_an_hour"], "dollars_an_hour": row["dollars_an_hour"]})

    def forget(self, machine):
        (self.folder / "machines" / f"{machine}.json").unlink(missing_ok=True)

    def machines(self):
        return [json.loads(path.read_text()) for path in sorted((self.folder / "machines").glob("*.json"))]

    def sweep(self):
        """Ends what runs that were cut off left behind: their machines, worktrees and places."""
        for name in {*self.running(), *(row["slice"] for row in self.machines())}:
            held = self.lock(name)
            if not held:
                continue
            with held:
                dollars, left = 0.0, False
                for row in (row for row in self.machines() if row["slice"] == name):
                    try:
                        self.provider(row).delete(row["id"])
                    except (providers.Refused, Stop) as no:
                        say(f"machine {row['id']} of {name} is NOT deleted: {no}")
                        left = True
                        continue
                    dollars += min((time.time() - row["began"]) / 3600 * row["dollars_an_hour"], row["most_dollars"])
                    self.forget(row["id"])
                if left:
                    continue
                folder = self.folder / "wt" / name
                if folder.exists():
                    remove_worktree(self.root, folder)
                if (self.folder / "running" / f"{name}.json").exists():
                    ended = self.running()[name].get("ended")
                    self.log(*(("clean", name) if ended else ("end", name)), dollars=round(dollars, 4),
                             **({} if ended else {"result": "not done", "reason": "its run was cut off"}))
                    (self.folder / "running" / f"{name}.json").unlink()


def write_json(path, value):
    part = path.with_suffix(".part")
    part.write_text(json.dumps(value))
    part.replace(path)


def admit(state, settings, name, candidates, worker_dollars, minutes):
    """Takes a place for a slice. All runs ask one after the other, so two can't take the last one."""
    reasons, limits = [], settings["limits"]
    with state.lock("admission", wait=True):
        taken = state.running()
        for place in candidates:
            row, most = place.row, worker_dollars + (place.row["dollars_an_hour"] * (minutes + OVERHEAD) / 60 if place.rented else 0)
            there = sum(one["place"] == row["name"] for one in taken.values())
            money = state.spent() + sum(one["most_dollars"] for one in taken.values()) + most
            if len(taken) >= limits["at_once"]:
                raise NoPlace(f"{len(taken)} slices run already, the limit is {limits['at_once']}")
            if there >= row["at_once"]:
                why = f"{there} of {row['at_once']} taken"
            elif most and money > limits.get("dollars_a_month", float("inf")):
                why = f"the month could cost ${money:.2f}, the limit is ${limits['dollars_a_month']:g}"
            else:
                why = place.refuses()
            if why is None:
                write_json(state.folder / "running" / f"{name}.json", {"place": row["name"], "most_dollars": most, "since": time.time()})
                return place
            reasons.append(f"{row['name']}: {why}")
    raise NoPlace("no free place. " + "; ".join(reasons))


# One slice.

def changes(folder, old, new):
    """[(mode, blob, path)] between two commits. Mode 000000 is a deleted file."""
    parts = git(folder, "diff-tree", "-r", "-z", "--no-renames", "--raw", "--no-abbrev", old, new, raw=True).split(b"\0")
    return [(row.split()[1].decode(), row.split()[3].decode(), path.decode(errors="surrogateescape"))
            for row, path in zip(parts[::2], parts[1::2])]


class Job:
    def __init__(self, root, state, settings, slice_, base):
        self.root, self.state, self.settings, self.slice, self.base = root, state, settings, slice_, base
        self.folder = state.folder / "runs" / slice_.name
        self.relay, self.head, self.brought = None, base, True

    def env(self):
        return clean_env(key_names(self.settings))

    def allowed(self, mode, path):
        return mode in ("000000", "100644", "100755") and matches(path, self.slice.files)

    def bring(self, place, message):
        """Writes the work onto the slice's branch, only its own files. Returns (changed paths, refused paths)."""
        tip = place.bring(message)
        self.brought = True
        back = place.back
        net = [(mode, sha, path, back(path)) for mode, sha, path in changes(place.git, place.base, tip)]
        refused = [(path, real) for mode, _, path, real in net if not self.allowed(mode, real)]
        if refused:
            patch = git(place.git, "diff", "--binary", place.base, tip, "--", *(path for path, _ in refused), raw=True)
            (self.folder / "refused.patch").write_bytes(back(patch.decode(errors="surrogateescape")).encode(errors="surrogateescape"))
        linear = git(place.git, "merge-base", place.base, tip, ok=(0, 1)) == place.base
        steps = git(place.git, "rev-list", "--reverse", "--first-parent", f"{place.base}..{tip}").split() if linear else [tip]
        head, last, env = self.base, place.base, {"GIT_INDEX_FILE": str(self.folder / "index")}
        git(self.root, "read-tree", self.base, env=env)
        for step in steps:
            lines = []
            for mode, sha, path in changes(place.git, last, step):
                real = back(path)
                if not self.allowed(mode, real):
                    continue
                if place.rented and mode != "000000":
                    body = blobs(place.git, [sha])[0]
                    with contextlib.suppress(UnicodeDecodeError):
                        body = back(body.decode("utf-8")).encode()
                    sha = git(self.root, "hash-object", "-w", "--stdin", given=body)
                lines.append(f"{mode} {sha}\t{real}\0")
            last = step
            if not lines:
                continue
            lines.sort(key=lambda line: not line.startswith("000000"))           # a file can take the place of a folder
            git(self.root, "update-index", "--replace", "-z", "--index-info", given="".join(lines).encode(errors="surrogateescape"), env=env)
            text = back(git(place.git, "log", "-1", "--format=%B", step))
            head = self.commit(git(self.root, "write-tree", env=env), head, text or message)
        self.point(head)
        return sorted(real for mode, _, _, real in net if self.allowed(mode, real)), sorted(real for _, real in refused)

    def commit(self, tree, parent, text):
        return git(self.root, "commit-tree", tree, "-p", parent, "-F", "-", given=text.encode(errors="surrogateescape"))

    def point(self, head):
        if head != self.head or head != self.base:
            git(self.root, "update-ref", f"refs/heads/{self.slice.branch}", head)
        self.head = head

    def brief(self, trouble):
        tests = self.settings.get("tests", {}).get("min", 1)
        text = [self.slice.brief.strip(), "", "You may change only these files. Anything else you change is refused:",
                *(f"  {one}" for one in self.slice.files), "",
                f"Afterwards this has to pass here, with at least {tests} test(s):", *(f"  {check}" for check in self.slice.checks),
                "", "Your work is taken from this folder, committed or not."]
        return "\n".join([*text, *(["", "The last try isn't done: " + trouble] if trouble else [])]) + "\n"

    def check(self, place, changed, number, deadline):
        """Runs the checks. Returns why they don't count as passed, or None."""
        place.put("changed", "".join(path + "\n" for path in changed))
        for i, command in enumerate(self.slice.checks):
            code, ended, said = place.execute(command, {"SLICE_CHANGED": f"{place.home}/changed"}, self.folder / f"{number}-check-{i + 1}.log", deadline)
            plain = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", said)
            tests, tail = self.settings.get("tests", {}), "\n\n" + plain[-6000:]
            ran = common.parse_tests_run(plain, {"regex": tests["regex"]} if "regex" in tests else None)
            if ended > 0 or code == 137:
                raise NotDone("no memory was left during the check")
            if code in (126, 127) or code and not ran:
                return f"the check didn't load, exit {code}{tail}"
            if code:
                return f"the check failed, exit {code}{tail}"
            if ran < max(tests.get("min", 1), 1):
                return f"the check ran {ran} tests{tail}"
            touched = place.utility(f"cd {place.tree} && git status --porcelain --untracked-files=no").decode(errors="replace").strip()
            if touched:
                return f"the check itself changed files: {place.back(touched)[:300]}"
        return None

    def work(self, place):
        """The worker and its check, as often as the worker may try. Returns when the check passed."""
        deadline = time.monotonic() + 60 * self.slice.minutes
        worker, trouble = self.slice.worker, None
        if worker and "relay" in worker:
            self.relay = Relay(worker["relay"], worker.get("dollars"), place.random(16))
        for number in range(1, (worker or {}).get("rounds", 3 if worker else 1) + 1):
            changed = []
            if worker:
                place.put("brief", self.brief(trouble))
                env = {"SLICE_BRIEF": f"{place.home}/brief"}
                if self.relay:
                    env.update(SLICE_API_URL=f"http://127.0.0.1:{self.relay.port}", SLICE_API_KEY=self.relay.token)
                self.brought = False
                code, ended, said = place.execute(worker["command"], env, self.folder / f"{number}-worker.log", deadline,
                                                  self.relay.port if self.relay else None)
                changed, refused = self.bring(place, f"slice {self.slice.name}: try {number}")
                if code == 137 or code and ended > 0:
                    raise NotDone("no memory was left for the worker")
                trouble = (f"the worker ended with {code}\n\n{said[-3000:]}" if code else
                           f"it changed files that aren't its own: {', '.join(refused)}" if refused else
                           "the worker changed nothing" if self.slice.files and not changed else None)
                if trouble:
                    continue
            trouble = self.check(place, changed, number, deadline)
            if trouble is None:
                return
        raise NotDone(trouble)


def finish(job, place, reason, began):
    """Brings back what there is, gives the place back and writes the last line. A second Ctrl-C doesn't stop it."""
    name, lost = job.slice.name, isinstance(reason, Lost)
    if not job.brought and not lost:
        try:
            _, refused = job.bring(place, f"slice {name}: unfinished")
            if refused:
                say(f"{name}: refused, not its own: {', '.join(refused)}")
        except (NotDone, Stop, subprocess.SubprocessError) as no:
            say(f"{name}: its last work didn't come back: {no}")
    gone = True
    try:
        place.stop()
    except (providers.Refused, NotDone) as no:
        gone = not place.rented
        if place.rented:                         # its cost up to now is in the last line, the rest comes with `clean`
            row = {"place": place.row["name"], "most_dollars": OVERHEAD / 60 * place.row["dollars_an_hour"], "since": began, "ended": True}
            write_json(job.state.folder / "running" / f"{name}.json", row)
            job.state.remember(place.machine, place.row, name, time.time(), 60 * OVERHEAD)
        say(f"{name}: machine {place.machine} is NOT deleted, run `clean`: {no}" if place.rented else f"{name}: {no}")
    why = str(reason).split("\n")[0][:300] if reason else None
    if reason and job.head != job.base:
        text = f"slice {name}: unfinished, {why}"
        job.point(job.commit(git(job.root, "rev-parse", f"{job.head}^{{tree}}"), job.head, text))
    if job.relay:
        job.relay.close()
    machine = place.cost() if place.rented else 0.0
    unknown = job.relay.blind if job.relay else bool(job.slice.worker) and "plain" not in job.slice.worker
    dollars = None if unknown and not (machine or job.relay) else round(machine + (job.relay.spent if job.relay else 0), 4)
    more = {"cost_is_partial": True} if unknown and dollars is not None else {}
    minutes = round((time.time() - began) / 60, 1)
    job.state.log("end", name, result="not done" if reason else "done", reason=why, place=place.row["name"], minutes=minutes,
                  dollars=dollars, base=job.base, head=job.head, **more)
    for left in ("parcel.git", "index"):
        path = job.folder / left
        shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    if gone:
        (job.state.folder / "running" / f"{name}.json").unlink(missing_ok=True)
    cost = "cost unknown" if dollars is None else f"${dollars:.2f}{' or more' if more else ''}"
    where = f"{job.slice.branch} at {job.head[:10]}" if job.head != job.base else "no commits"
    say(f"{name}: {'NOT DONE, ' + why if reason else 'done'}. {place.row['name']}, {minutes} min, {cost}, {where}, logs in {job.folder}")


def run_one(root, state, settings, slice_, base, only):
    if git(root, "rev-parse", "-q", "--verify", f"refs/heads/{slice_.branch}", ok=(0, 1)):
        raise Stop(f"{slice_.branch} is there already. Take another name and `--base {slice_.branch}` to go on from it, or `clean {slice_.name}`")
    held = state.lock(slice_.name)
    if not held:
        raise Stop(f"{slice_.name} runs already")
    job = Job(root, state, settings, slice_, base)
    if slice_.worker and "relay" in slice_.worker:
        key_of(slice_.worker["relay"]["key_env"])
    places = [(Here if row["kind"] == "local" else Rented)(row, job) for row in settings["places"] if only in (None, row["name"])]
    if not places:
        raise Stop(f"no place {only} in the settings")
    refusals = []
    while True:
        try:
            place = admit(state, settings, slice_.name, places, slice_.dollars(), slice_.minutes) if places else None
        except NoPlace as no:
            raise NoPlace("; ".join([str(no), *refusals])) from None
        if place is None:
            raise NoPlace("no free place. " + "; ".join(refusals))
        began, reason = time.time(), None
        try:
            shutil.rmtree(job.folder, ignore_errors=True)
            job.folder.mkdir(parents=True)
            place.prepare()
        except BaseException:
            (state.folder / "running" / f"{slice_.name}.json").unlink(missing_ok=True)
            shutil.rmtree(job.folder, ignore_errors=True)
            raise
        try:
            state.log("start", slice_.name, place=place.row["name"], base=base)
            place.start()
            job.work(place)
        except KeyboardInterrupt:
            reason = NotDone("it was stopped by hand")
        except providers.Refused as no:
            reason = NotDone(str(no))
            if place.machine is None:            # it never started, so another place may take it
                places.remove(place)
                refusals.append(f"{place.row['name']}: {no}")
                state.log("end", slice_.name, result="not started", reason=str(no), place=place.row["name"], dollars=0.0)
                (state.folder / "running" / f"{slice_.name}.json").unlink(missing_ok=True)
                continue
        except (NotDone, Stop) as no:
            reason = no
        except Exception as error:               # a fault of this tool still has to delete the machine
            reason = NotDone(f"slice-workers failed: {error!r}")
        try:
            with Hold():
                finish(job, place, reason, began)
        except KeyboardInterrupt:
            pass
        held.close()
        return 1 if reason else 0


# Many slices, and joining them.

def overlap(slices, paths):
    """Two slices that may change the same file, or None."""
    for i, one in enumerate(slices):
        for two in slices[i + 1:]:
            if one.name == two.name:
                return f"two slices are called {one.name}"
            both = [p for p in {*paths, *one.files, *two.files} if matches(p, one.files) and matches(p, two.files)]
            if both or set(one.files) & set(two.files):
                return f"{one.name} and {two.name} may both change {min(both or set(one.files) & set(two.files))}"
    return None


def run_many(root, state, slices, settings, base, only, at_once):
    """Starts the next slice when a place is free. Each runs in a process of its own."""
    waiting, running, results = list(slices), {}, {}
    most, told, rest = min(at_once or settings["limits"]["at_once"], settings["limits"]["at_once"]), None, 0.0
    alone = time.monotonic()                     # since when none of these slices ran
    try:
        while waiting or running:
            while waiting and len(running) < most and time.monotonic() >= rest:
                one = waiting.pop(0)
                log = open(state.folder / "runs" / f"{one.name}.out", "w+")
                command = [*SELF, "run", one.path, "--base", base, *(["--place", only] if only else [])]
                running[one.name] = (one, subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True), log)
            for name, (one, process, log) in list(running.items()):
                if process.poll() is None:
                    continue
                del running[name]
                log.seek(0)
                said = log.read().strip()
                log.close()
                (state.folder / "runs" / f"{name}.out").unlink(missing_ok=True)
                if process.returncode == 3:
                    waiting.insert(0, one)
                    rest = time.monotonic() + 15
                    if said != told:
                        say(f"waiting: {said}")
                    told = said
                    continue
                alone = time.monotonic()
                rest = 0.0                       # one ended, so a place may be free
                results[name] = process.returncode
                say(said)
            if waiting and not running and time.monotonic() - alone > PATIENCE:
                break                            # no place for minutes, and no slice of ours that could free one
            time.sleep(0.2)
    except KeyboardInterrupt:
        with Hold():
            say("stopping: each slice brings back what it has and deletes its machine")
            for _, process, _ in running.values():
                process.send_signal(signal.SIGINT)
            for one, process, log in running.values():
                if process.wait() == 3:
                    waiting.append(one)
                    continue
                log.seek(0)
                say(log.read().strip())
            Hold.waiting = False
    good = [one.name for one in slices if results.get(one.name) == 0]
    say(f"{len(good)} of {len(slices)} slices are done" + (f". Next: join {' '.join(good)}" if good else ""))
    if waiting:
        say("never started: " + ", ".join(one.name for one in slices if one in waiting))
    return 0 if len(good) == len(slices) else 1


def join(root, state, names):
    if git(root, "status", "--porcelain", "--untracked-files=no"):
        raise Stop("this worktree has changes that aren't committed")
    if not git(root, "symbolic-ref", "-q", "HEAD", ok=(0, 1)):
        raise Stop("no branch is checked out here")
    joined, out, conflict = [], [], None

    def is_in(commit):
        return subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", commit, "HEAD"], env=clean_env(), capture_output=True).returncode == 0

    for i, name in enumerate(names):
        end, head = state.last_end(name), git(root, "rev-parse", "-q", "--verify", f"refs/heads/slice/{name}", ok=(0, 1))
        why = ("it never ran to an end" if not end else f"not done, {end.get('reason')}" if end["result"] != "done" else
               "it changed nothing" if end["head"] == end["base"] else "its branch is gone" if not head else
               "its branch was changed after its check" if head != end["head"] else "it is in this branch already" if is_in(head) else None)
        if why:
            out.append((name, why))
            continue
        done = subprocess.run(["git", "-C", str(root), "merge", "--no-ff", "--no-edit", "-m", f"Join slice {name}", head], env=clean_env(),
                              capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if done.returncode == 0:
            joined.append(name)
            continue
        files = git(root, "diff", "--name-only", "--diff-filter=U").splitlines()
        git(root, "merge", "--abort", ok=(0, 128))
        before = {row["slice"]: row for row in state.rows() if row["event"] == "end" and row["result"] == "done" and row["slice"] != name}
        other = [one for one, row in before.items() if row["head"] != row["base"] and is_in(row["head"])
                 and {path for _, _, path in changes(root, row["base"], row["head"])} & set(files)]
        if files:
            conflict = f"{name} conflicts with {', '.join(other) or 'what this branch had already'} in {', '.join(files)}"
        else:
            conflict = f"{name} can't be merged: {(done.stderr or done.stdout).strip()[-300:]}"
        out += [(name, "conflict"), *((later, "not tried, the join stopped before it") for later in names[i + 1:])]
        break
    say(f"joined: {', '.join(joined) or 'none'}")
    for name, why in out:
        say(f"left out: {name}: {why}")
    if conflict:
        say(f"STOPPED: {conflict}")
    return 1 if conflict or any(why != "it is in this branch already" for _, why in out) else 0


# Templates, status and cleaning up.

def template(root, state, settings, action, name):
    row = next((row for row in settings["places"] if row["name"] == name and row["kind"] != "local"), None)
    if not row:
        raise Stop(f"no rented place {name} in the settings")
    path = state.folder / "templates" / f"{name}.json"
    old = json.loads(path.read_text()) if path.exists() else None
    owner = f"template-{name}"
    held = state.lock(owner)
    if not held:
        raise Stop(f"a template for {name} is being made already")
    if action == "delete":
        if old:
            state.provider(row).delete(old["id"])
            path.unlink()
        say(f"{name} has no template now")
        return 0
    minutes = row.get("setup_minutes", 60)
    made = argparse.Namespace(name=owner, files=[], minutes=minutes, brief="", checks=[], worker=None, branch="")
    job = Job(root, state, settings, made, git(root, "rev-parse", "HEAD"))
    place = Rented(row, job)
    place.refuses = lambda: None
    key_of(row["key_env"])
    limits = {**settings, "limits": {**settings["limits"], "at_once": 10**6}, "places": [row]}
    admit(state, limits, owner, [place], 0.0, minutes)
    began, reason = time.time(), None
    try:
        shutil.rmtree(job.folder, ignore_errors=True)
        job.folder.mkdir(parents=True)
        place.prepare()
        for command in (row.get("prepare", ""), row.get("setup", "")):
            place.parcel.text(command)
        state.log("start", owner, place=name, base=job.base)
        place.start(minutes, template=False)
        end = time.monotonic() + 60 * minutes
        place.utility("mkdir -p ~/slice/tree")
        for step in ("prepare", "setup"):
            if step == "setup":
                place.send()
            if step in row:
                code, ended, _ = place.execute(row[step], {}, job.folder / f"{step}.log", end)
                if code or ended > 0:
                    raise NotDone(f"{step} ended with {code}{', no memory was left' if ended > 0 else ''}")
        place.utility("sync")
        with Hold():
            place.provider.stop(place.machine)
            write_json(path, {"id": place.machine, "made": time.strftime("%Y-%m-%d %H:%M"), "base": job.base})
            state.forget(place.machine)
    except KeyboardInterrupt:
        reason = "it was stopped by hand"
    except (NotDone, providers.Refused, Stop) as no:
        reason = str(no)
    except Exception as error:                   # a fault of this tool still has to delete the machine
        reason = f"slice-workers failed: {error!r}"
    done = path.exists() and json.loads(path.read_text())["id"] == place.machine
    with Hold():
        gone = True
        for machine in [old["id"]] if done and old else [place.machine] if not done and place.machine else []:
            try:
                state.provider(row).delete(machine)
                state.forget(machine)
            except providers.Refused as no:
                gone = False
                if done:
                    state.remember(machine, row, owner, time.time(), 0)
                say(f"machine {machine} is NOT deleted, run `clean`: {no}")
        state.log("end", owner, result="done" if done else "not done", reason=reason, place=name, dollars=round(place.cost(), 4))
        if gone:
            (state.folder / "running" / f"{owner}.json").unlink(missing_ok=True)
        shutil.rmtree(job.folder / "parcel.git", ignore_errors=True)
    say(f"{name}: " + (f"template {place.machine} is ready" if done else f"NOT DONE, {reason}") + f", ${place.cost():.2f}, logs in {job.folder}")
    return 0 if done else 1


def status(root, state, settings):
    for name, row in sorted(state.running().items()):
        say(f"runs: {name} on {row['place']} for {(time.time() - row['since']) / 60:.0f} min")
    last = {}
    for row in state.rows():
        if row["event"] == "end":
            last[row["slice"]] = row
    for name, row in last.items():
        cost = "cost unknown" if row.get("dollars") is None else f"${row['dollars']:.2f}"
        say(f"ended: {name}: {row['result']}{', ' + row['reason'] if row.get('reason') else ''}, {cost}, {row['time'][:16]}")
    for row in state.machines():
        say(f"machine: {row['id']} on {row['place']} for {row['slice']}")
    for path in sorted((state.folder / "templates").glob("*.json")):
        row = json.loads(path.read_text())
        say(f"template: {row['id']} for {path.stem}, made {row['made']} from {row['base'][:10]}")
    limit = settings["limits"].get("dollars_a_month")
    say(f"this month: ${state.spent():.2f}" + (f" of ${limit:g}" if limit is not None else ""))
    return 0


def clean(root, state, names):
    state.sweep()
    kept, known = [], git(root, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/slice/").splitlines()
    for line in known:
        branch, head = line.split()
        name = branch.split("/", 1)[1]
        held = state.lock(name)
        if not held:
            kept.append(f"{name} runs")
            continue
        with held:
            inside = subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", head, "HEAD"], env=clean_env(), capture_output=True).returncode == 0
            if not inside and name not in names:
                kept.append(f"{name} isn't in this branch")
                continue
            git(root, "update-ref", "-d", f"refs/heads/{branch}", head)
            shutil.rmtree(state.folder / "runs" / name, ignore_errors=True)
            say(f"deleted: {branch}, it was at {head[:10]}")
    for one in kept:
        say(f"kept: {one}")
    for row in state.machines():
        say(f"machine {row['id']} is still there, for {row['slice']}")
    return 0


def main(arguments=None):
    parser = argparse.ArgumentParser(prog="slice_workers.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run")
    one.add_argument("slices", nargs="+")
    one.add_argument("--base", default="HEAD")
    one.add_argument("--place")
    one.add_argument("--at-once", type=int)
    commands.add_parser("join").add_argument("names", nargs="+")
    one = commands.add_parser("template")
    one.add_argument("action", choices=["make", "delete"])
    one.add_argument("place")
    commands.add_parser("status")
    commands.add_parser("clean").add_argument("names", nargs="*")
    asked = parser.parse_args(arguments)
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, on_signal)
    try:
        root = common.repo_root(os.getcwd())
        if not root:
            raise Stop("this isn't a Git repository")
        root = Path(root)
        settings, state = load_settings(root), State(root)
        if asked.command == "run":
            slices = [Slice(path, settings) for path in asked.slices]
            try:
                base = git(root, "rev-parse", "--verify", f"{asked.base}^{{commit}}")
            except NotDone:
                raise Stop(f"no commit {asked.base}") from None
            state.sweep()
            if len(slices) == 1:
                return run_one(root, state, settings, slices[0], base, asked.place)
            both = overlap(slices, [path for _, _, path in tree_of(root, base)])
            if both:
                raise Stop(both)
            return run_many(root, state, slices, settings, base, asked.place, asked.at_once)
        if asked.command == "join":
            return join(root, state, asked.names)
        if asked.command == "template":
            return template(root, state, settings, asked.action, asked.place)
        return status(root, state, settings) if asked.command == "status" else clean(root, state, asked.names)
    except (Stop, NotDone, providers.Refused) as no:
        say(f"slice-workers: {no}")
        return 2
    except NoPlace as no:
        say(f"slice-workers: {no}")
        return 3
    except KeyboardInterrupt:
        say("slice-workers: stopped")
        return 130


if __name__ == "__main__":
    sys.exit(main())
